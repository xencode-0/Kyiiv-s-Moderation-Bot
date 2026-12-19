import json
import logging
import random
from typing import Optional

import discord
from discord.ext import commands, tasks

from core import ui, utils
from core.checks import gate, can_use

log = logging.getLogger(__name__)


def requirement_error(row: dict, member: discord.Member) -> Optional[str]:
    now = utils.utcnow()
    if row["min_account_days"] and (now - member.created_at).total_seconds() < row["min_account_days"] * 86400:
        return f"Your account must be at least **{utils.format_duration(row['min_account_days'] * 86400)}** old."
    if row["min_server_days"] and (member.joined_at is None or (now - member.joined_at).total_seconds() < row["min_server_days"] * 86400):
        return f"You must have been in this server for at least **{utils.format_duration(row['min_server_days'] * 86400)}**."
    ids = {r.id for r in member.roles}
    missing = [r for r in json.loads(row["required_roles"]) if r not in ids]
    if missing:
        return "You need the role(s): " + ", ".join(f"<@&{r}>" for r in missing)
    if any(r in ids for r in json.loads(row["excluded_roles"])):
        return "A role you have is excluded from this giveaway."
    return None


def giveaway_embed(row: dict, entries: int = 0) -> discord.Embed:
    ends = utils.from_ts(row["ends_at"])
    if row["cancelled"]:
        e = discord.Embed(title=f"🚫 {row['prize']}", description="This giveaway was cancelled.", color=utils.ERROR)
    elif row["ended"]:
        winners = json.loads(row["winner_ids"])
        e = discord.Embed(title=f"🎉 {row['prize']}", color=0x95A5A6,
                          description="**Winner(s):** " + (", ".join(f"<@{w}>" for w in winners) if winners else "No valid entries.") + f"\nEnded {discord.utils.format_dt(ends, 'R')}")
    else:
        e = discord.Embed(title=f"🎉 {row['prize']}", color=utils.BRAND,
                          description=f"Click **Enter** below to join!\n\n⏰ Ends {discord.utils.format_dt(ends, 'R')} ({discord.utils.format_dt(ends, 'f')})")
    e.add_field(name="Hosted by", value=f"<@{row['host_id']}>")
    e.add_field(name="Winners", value=str(row["winners"]))
    reqs = []
    if row["min_account_days"]:
        reqs.append(f"Account age ≥ {utils.format_duration(row['min_account_days'] * 86400)}")
    if row["min_server_days"]:
        reqs.append(f"Server membership ≥ {utils.format_duration(row['min_server_days'] * 86400)}")
    if json.loads(row["required_roles"]):
        reqs.append("Required: " + " ".join(f"<@&{r}>" for r in json.loads(row["required_roles"])))
    if json.loads(row["excluded_roles"]):
        reqs.append("Excluded: " + " ".join(f"<@&{r}>" for r in json.loads(row["excluded_roles"])))
    if reqs:
        e.add_field(name="Requirements", value="\n".join(reqs), inline=False)
    e.set_footer(text=f"Giveaway #{row['id']} • {entries} entr{'y' if entries == 1 else 'ies'}")
    return e


def entry_view(giveaway_id: int, disabled: bool = False) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    item = EnterButton(giveaway_id)
    item.item.disabled = disabled
    view.add_item(item)
    return view


class EnterButton(discord.ui.DynamicItem[discord.ui.Button], template=r"gw:enter:(?P<id>\d+)"):
    on_error = ui.dynamic_on_error

    def __init__(self, giveaway_id: int):
        super().__init__(discord.ui.Button(label="Enter", emoji="🎉", style=discord.ButtonStyle.success, custom_id=f"gw:enter:{giveaway_id}"))
        self.giveaway_id = giveaway_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(int(match["id"]))

    async def callback(self, interaction: discord.Interaction):
        db = interaction.client.db
        row = await db.fetchone("SELECT * FROM giveaways WHERE id = ?", (self.giveaway_id,))
        if not row or row["ended"] or row["cancelled"] or row["ends_at"] <= utils.now_ts():
            return await interaction.response.send_message(embed=utils.error("This giveaway has ended."), ephemeral=True)
        member = interaction.user
        if not isinstance(member, discord.Member):
            return
        existing = await db.fetchone("SELECT 1 AS x FROM giveaway_entries WHERE giveaway_id = ? AND user_id = ?", (row["id"], member.id))
        if existing:
            await db.execute("DELETE FROM giveaway_entries WHERE giveaway_id = ? AND user_id = ?", (row["id"], member.id))
            note = "You left the giveaway."
        else:
            err = requirement_error(row, member)
            if err:
                return await interaction.response.send_message(embed=utils.error(err), ephemeral=True)
            await db.execute("INSERT INTO giveaway_entries (giveaway_id, user_id) VALUES (?, ?) ON CONFLICT DO NOTHING", (row["id"], member.id))
            note = "🎉 You're in! Good luck. Click again to leave."
        count = await db.fetchval("SELECT COUNT(*) FROM giveaway_entries WHERE giveaway_id = ?", (row["id"],), 0)
        await interaction.response.edit_message(embed=giveaway_embed(row, count))
        await interaction.followup.send(note, ephemeral=True)


class Giveaways(commands.Cog):
    category = "Giveaways"
    emoji = "🎁"
    description = "Persistent giveaways with entry requirements, rerolls and live countdowns."

    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_dynamic_items(EnterButton)
        self.checker.start()

    async def cog_unload(self):
        self.checker.cancel()

    async def _find(self, ctx, ref: int) -> Optional[dict]:
        row = await self.bot.db.fetchone("SELECT * FROM giveaways WHERE guild_id = ? AND (id = ? OR message_id = ?)", (ctx.guild.id, ref, ref))
        if not row:
            await ctx.send(embed=utils.error("I couldn't find that giveaway. Use its number (shown in the footer) or message ID."))
        return row

    async def _message(self, row) -> Optional[discord.Message]:
        channel = self.bot.get_channel(row["channel_id"])
        if channel is None or not row["message_id"]:
            return None
        try:
            return await channel.fetch_message(row["message_id"])
        except discord.HTTPException:
            return None

    async def _pick(self, row, count: int, exclude=()) -> list:
        guild = self.bot.get_guild(row["guild_id"])
        if guild is None:
            return []
        ids = [r["user_id"] for r in await self.bot.db.fetchall("SELECT user_id FROM giveaway_entries WHERE giveaway_id = ?", (row["id"],)) if r["user_id"] not in exclude]
        random.shuffle(ids)
        winners = []
        for uid in ids:
            if len(winners) >= count:
                break
            member = guild.get_member(uid)
            if member is None:
                try:
                    member = await guild.fetch_member(uid)
                except discord.HTTPException:
                    continue
            ids_roles = {r.id for r in member.roles}
            if member.bot or any(r in ids_roles for r in json.loads(row["excluded_roles"])) or not all(r in ids_roles for r in json.loads(row["required_roles"])):
                continue
            winners.append(uid)
        return winners

    async def finish(self, row: dict, *, reroll_count: Optional[int] = None) -> list:
        """End a giveaway (or reroll when reroll_count is set). Returns the winner IDs."""
        previous = json.loads(row["winner_ids"])
        winners = await self._pick(row, reroll_count or row["winners"], exclude=previous if reroll_count else ())
        all_winners = previous + winners if reroll_count else winners
        await self.bot.db.execute("UPDATE giveaways SET ended = 1, winner_ids = ? WHERE id = ?", (json.dumps(all_winners), row["id"]))
        row = {**row, "ended": 1, "winner_ids": json.dumps(winners if not reroll_count else all_winners)}
        message = await self._message(row)
        count = await self.bot.db.fetchval("SELECT COUNT(*) FROM giveaway_entries WHERE giveaway_id = ?", (row["id"],), 0)
        if message:
            try:
                await message.edit(embed=giveaway_embed(row, count), view=entry_view(row["id"], disabled=True))
            except discord.HTTPException:
                pass
        channel = self.bot.get_channel(row["channel_id"])
        if channel:
            if winners:
                text = f"🎉 Congratulations {', '.join(f'<@{w}>' for w in winners)}! You won **{row['prize']}**!"
            else:
                text = f"😢 No valid entries for **{row['prize']}**, so there are no winners."
            try:
                await channel.send(text, reference=message if message else None, allowed_mentions=discord.AllowedMentions(users=True))
            except discord.HTTPException:
                log.warning("Couldn't announce giveaway %s", row["id"])
        return winners

    @tasks.loop(seconds=5)
    async def checker(self):
        try:
            rows = await self.bot.db.fetchall("SELECT * FROM giveaways WHERE ended = 0 AND cancelled = 0 AND ends_at <= ?", (utils.now_ts(),))
            for row in rows:
                try:
                    await self.finish(row)
                except Exception:
                    log.exception("Failed to end giveaway %s", row["id"])
                    await self.bot.db.execute("UPDATE giveaways SET ended = 1 WHERE id = ?", (row["id"],))
        except Exception:
            log.exception("Giveaway checker error")

    @checker.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    # --------------------------------------------------------------- commands
    @commands.group(name="giveaway", aliases=["gw"], invoke_without_command=True, usage="", help="Create and manage giveaways.", extras={"examples": ["!giveaway start 1h 1 Discord Nitro"]})
    async def giveaway(self, ctx):
        await ctx.send(embed=utils.command_usage_embed(ctx, ctx.command))

    @giveaway.command(name="start", usage="<duration> <winners> <prize> [--channel #c] [--minaccount 7d] [--minserver 3d] [--role @r ...] [--exclude @r ...]",
                      help="Start a giveaway. Optional flags add requirements.",
                      extras={"examples": ["!giveaway start 1h 1 Discord Nitro", "!giveaway start 2d 3 Steam Key --minserver 7d --role @Member --exclude @Muted --channel #giveaways"]})
    @gate("giveaway_roles", "manage_guild")
    @commands.bot_has_permissions(send_messages=True, embed_links=True)
    async def gw_start(self, ctx, duration: utils.Duration, winners: int, *, args: str):
        prize, flags = utils.split_flags(args, ["channel", "minaccount", "minserver", "role", "exclude"])
        if not prize or len(prize) > 200:
            return await ctx.send(embed=utils.error("Give a prize (max 200 characters)."))
        if duration.total_seconds() < 10:
            return await ctx.send(embed=utils.error("Giveaways must last at least 10 seconds."))
        if not 1 <= winners <= 20:
            return await ctx.send(embed=utils.error("Winners must be between 1 and 20."))
        channel = ctx.channel
        if flags.get("channel"):
            channel = await commands.TextChannelConverter().convert(ctx, flags["channel"].split()[0])
        if not channel.permissions_for(ctx.guild.me).send_messages:
            return await ctx.send(embed=utils.error(f"I can't send messages in {channel.mention}."))
        try:
            min_acc = utils.parse_duration(flags["minaccount"]).total_seconds() / 86400 if flags.get("minaccount") else 0
            min_srv = utils.parse_duration(flags["minserver"]).total_seconds() / 86400 if flags.get("minserver") else 0
        except ValueError as exc:
            return await ctx.send(embed=utils.error(str(exc)))
        required = [r.id for r in await utils.parse_roles(ctx, flags.get("role", ""))]
        excluded = [r.id for r in await utils.parse_roles(ctx, flags.get("exclude", ""))]
        res = await self.bot.db.execute(
            "INSERT INTO giveaways (guild_id, channel_id, prize, host_id, winners, ends_at, min_account_days, min_server_days, required_roles, excluded_roles) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ctx.guild.id, channel.id, prize, ctx.author.id, winners, utils.now_ts() + duration.total_seconds(), min_acc, min_srv, json.dumps(required), json.dumps(excluded)))
        row = await self.bot.db.fetchone("SELECT * FROM giveaways WHERE id = ?", (res.lastrowid,))
        try:
            msg = await channel.send(embed=giveaway_embed(row), view=entry_view(row["id"]))
        except discord.HTTPException:
            await self.bot.db.execute("DELETE FROM giveaways WHERE id = ?", (row["id"],))
            raise
        await self.bot.db.execute("UPDATE giveaways SET message_id = ? WHERE id = ?", (msg.id, row["id"]))
        if channel != ctx.channel:
            await ctx.send(embed=utils.success(f"Giveaway #{row['id']} started in {channel.mention}."))

    @giveaway.command(name="end", usage="<id or message ID>", help="End a giveaway now and pick winners.", extras={"examples": ["!giveaway end 3"]})
    @gate("giveaway_roles", "manage_guild")
    async def gw_end(self, ctx, ref: int):
        row = await self._find(ctx, ref)
        if not row:
            return
        if row["ended"] or row["cancelled"]:
            return await ctx.send(embed=utils.error("That giveaway already ended. Use `reroll` to pick new winners."))
        winners = await self.finish(row)
        await ctx.send(embed=utils.success(f"Giveaway #{row['id']} ended with {len(winners)} winner(s)."))

    @giveaway.command(name="reroll", usage="<id or message ID> [count]", help="Pick new winner(s) for an ended giveaway.", extras={"examples": ["!giveaway reroll 3", "!giveaway reroll 3 2"]})
    @gate("giveaway_roles", "manage_guild")
    async def gw_reroll(self, ctx, ref: int, count: int = 1):
        row = await self._find(ctx, ref)
        if not row:
            return
        if not row["ended"] or row["cancelled"]:
            return await ctx.send(embed=utils.error("Only ended giveaways can be rerolled."))
        if not 1 <= count <= 20:
            return await ctx.send(embed=utils.error("Count must be between 1 and 20."))
        winners = await self.finish(row, reroll_count=count)
        if not winners:
            await ctx.send(embed=utils.warning("There were no other valid entries to pick from."))

    @giveaway.command(name="cancel", usage="<id or message ID>", help="Cancel a running giveaway without picking winners.", extras={"examples": ["!giveaway cancel 3"]})
    @gate("giveaway_roles", "manage_guild")
    async def gw_cancel(self, ctx, ref: int):
        row = await self._find(ctx, ref)
        if not row:
            return
        if row["ended"] or row["cancelled"]:
            return await ctx.send(embed=utils.error("That giveaway is already over."))
        if self.bot.settings.get(ctx.guild.id, "confirm_actions") and not await ui.confirm(ctx, f"Cancel giveaway **#{row['id']}** ({row['prize']})?"):
            return
        await self.bot.db.execute("UPDATE giveaways SET cancelled = 1, ended = 1 WHERE id = ?", (row["id"],))
        row = {**row, "cancelled": 1, "ended": 1}
        message = await self._message(row)
        if message:
            try:
                await message.edit(embed=giveaway_embed(row), view=entry_view(row["id"], disabled=True))
            except discord.HTTPException:
                pass
        await ctx.send(embed=utils.success(f"Giveaway #{row['id']} cancelled."))

    @giveaway.command(name="list", help="Show active and recent giveaways.")
    async def gw_list(self, ctx):
        rows = await self.bot.db.fetchall("SELECT * FROM giveaways WHERE guild_id = ? AND cancelled = 0 ORDER BY ended ASC, ends_at DESC LIMIT 40", (ctx.guild.id,))
        lines = []
        for r in rows:
            state = "🟢 Ends " + discord.utils.format_dt(utils.from_ts(r["ends_at"]), "R") if not r["ended"] else "⚫ Ended"
            link = f"https://discord.com/channels/{ctx.guild.id}/{r['channel_id']}/{r['message_id']}" if r["message_id"] else ""
            lines.append(f"**#{r['id']}** [{utils.truncate(r['prize'], 60)}]({link}) • {r['winners']} winner(s) • {state}")
        await ui.send_pages(ctx, ui.paginate_lines(lines, title="🎁 Giveaways", empty="No giveaways yet."))

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload):
        row = await self.bot.db.fetchone("SELECT id FROM giveaways WHERE message_id = ? AND ended = 0", (payload.message_id,))
        if row:  # the giveaway message is gone: cancel so we don't try to announce on nothing
            await self.bot.db.execute("UPDATE giveaways SET cancelled = 1, ended = 1 WHERE id = ?", (row["id"],))


async def setup(bot):
    await bot.add_cog(Giveaways(bot))
