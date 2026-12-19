import json
import logging
from typing import Optional

import discord
from discord.ext import commands, tasks

from core import ui, utils
from core.checks import gate, can_use

log = logging.getLogger(__name__)
NUMBER_EMOJI = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]


async def tally(db, poll_id: int, n_options: int):
    counts = [0] * n_options
    for r in await db.fetchall("SELECT option_index, COUNT(*) AS c FROM poll_votes WHERE poll_id = ? GROUP BY option_index", (poll_id,)):
        if r["option_index"] < n_options:
            counts[r["option_index"]] = r["c"]
    voters = await db.fetchval("SELECT COUNT(DISTINCT user_id) FROM poll_votes WHERE poll_id = ?", (poll_id,), 0)
    return counts, voters


def poll_embed(row: dict, counts, voters: int) -> discord.Embed:
    options = json.loads(row["options"])
    total = sum(counts) or 1
    ended = bool(row["ended"])
    e = discord.Embed(title=f"📊 {row['question']}", color=0x95A5A6 if ended else utils.BRAND)
    best = max(counts) if ended and any(counts) else None
    for i, (opt, c) in enumerate(zip(options, counts)):
        crown = " 🏆" if best is not None and c == best else ""
        e.add_field(name=f"{NUMBER_EMOJI[i]} {opt}{crown}", value=f"{utils.progress_bar(c / total, 14)} **{c}** ({c * 100 // total}%)", inline=False)
    ends = discord.utils.format_dt(utils.from_ts(row["ends_at"]), "R")
    mode = "Multiple choice" if row["multi"] else "Single choice"
    e.description = ("**Final results**" if ended else f"Ends {ends}") + f" • {voters} voter{'s' if voters != 1 else ''}"
    e.set_footer(text=f"Poll #{row['id']} • {mode}")
    return e


def vote_view(row: dict, disabled: bool = False) -> Optional[discord.ui.View]:
    if row["style"] != "buttons":
        return None
    view = discord.ui.View(timeout=None)
    for i, opt in enumerate(json.loads(row["options"])):
        item = VoteButton(row["id"], i, opt)
        item.item.disabled = disabled
        view.add_item(item)
    return view


class VoteButton(discord.ui.DynamicItem[discord.ui.Button], template=r"poll:vote:(?P<id>\d+):(?P<idx>\d+)"):
    on_error = ui.dynamic_on_error

    def __init__(self, poll_id: int, index: int, label: str = "Option"):
        super().__init__(discord.ui.Button(label=utils.truncate(label, 70), emoji=NUMBER_EMOJI[index], style=discord.ButtonStyle.secondary, custom_id=f"poll:vote:{poll_id}:{index}"))
        self.poll_id, self.index = poll_id, index

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(int(match["id"]), int(match["idx"]))

    async def callback(self, interaction: discord.Interaction):
        db = interaction.client.db
        row = await db.fetchone("SELECT * FROM polls WHERE id = ?", (self.poll_id,))
        if not row or row["ended"] or row["ends_at"] <= utils.now_ts():
            return await interaction.response.send_message(embed=utils.error("This poll has ended."), ephemeral=True)
        uid = interaction.user.id
        had = await db.fetchone("SELECT 1 AS x FROM poll_votes WHERE poll_id = ? AND user_id = ? AND option_index = ?", (row["id"], uid, self.index))
        if had:
            await db.execute("DELETE FROM poll_votes WHERE poll_id = ? AND user_id = ? AND option_index = ?", (row["id"], uid, self.index))
            note = "Vote removed."
        else:
            if not row["multi"]:
                await db.execute("DELETE FROM poll_votes WHERE poll_id = ? AND user_id = ?", (row["id"], uid))
            await db.execute("INSERT INTO poll_votes (poll_id, user_id, option_index) VALUES (?, ?, ?) ON CONFLICT DO NOTHING", (row["id"], uid, self.index))
            note = f"Voted for **{utils.truncate(json.loads(row['options'])[self.index], 100)}**."
        counts, voters = await tally(db, row["id"], len(json.loads(row["options"])))
        await interaction.response.edit_message(embed=poll_embed(row, counts, voters))
        await interaction.followup.send(note, ephemeral=True)


class PollModal(ui.SafeModal, title="Create a poll"):
    question = discord.ui.TextInput(label="Question", max_length=200)
    options = discord.ui.TextInput(label="Options (one per line, 2-10)", style=discord.TextStyle.paragraph, max_length=800)
    duration = discord.ui.TextInput(label="Duration", placeholder="e.g. 30m, 6h, 2d", default="24h", max_length=10)
    mode = discord.ui.TextInput(label="Choice type: single or multiple", default="single", max_length=8)
    style = discord.ui.TextInput(label="Voting style: buttons or reactions", default="buttons", max_length=9)

    def __init__(self, cog, prompt: discord.Message):
        super().__init__()
        self.cog, self.prompt = cog, prompt

    async def on_submit(self, interaction: discord.Interaction):
        opts = [o.strip() for o in self.options.value.splitlines() if o.strip()]
        try:
            duration = utils.parse_duration(self.duration.value)
        except ValueError as exc:
            return await interaction.response.send_message(embed=utils.error(str(exc)), ephemeral=True)
        mode, style = self.mode.value.strip().lower(), self.style.value.strip().lower()
        if mode not in ("single", "multiple") or style not in ("buttons", "reactions"):
            return await interaction.response.send_message(embed=utils.error("Choice type must be `single`/`multiple` and style `buttons`/`reactions`."), ephemeral=True)
        err = await self.cog.make_poll(interaction.channel, interaction.user, self.question.value.strip(), opts, duration, mode == "multiple", style)
        if isinstance(err, str):
            return await interaction.response.send_message(embed=utils.error(err), ephemeral=True)
        await interaction.response.defer()
        try:
            await self.prompt.delete()
        except discord.HTTPException:
            pass


class CreatePollView(ui.OwnedView):
    def __init__(self, cog, author_id):
        super().__init__(author_id, timeout=300)
        self.cog = cog

    @discord.ui.button(label="Create poll", style=discord.ButtonStyle.primary, emoji="📊")
    async def create(self, interaction, button):
        await interaction.response.send_modal(PollModal(self.cog, self.message))


class Polls(commands.Cog):
    category = "Polls"
    emoji = "📊"
    description = "Button or reaction polls with live results, single or multiple choice."

    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_dynamic_items(VoteButton)
        self.checker.start()

    async def cog_unload(self):
        self.checker.cancel()

    async def make_poll(self, channel, author, question, options, duration, multi, style):
        if not question:
            return "A poll needs a question."
        if not 2 <= len(options) <= 10:
            return "Polls need between 2 and 10 options."
        if any(len(o) > 100 for o in options):
            return "Each option can be at most 100 characters."
        perms = channel.permissions_for(channel.guild.me)
        if not (perms.send_messages and perms.embed_links) or (style == "reactions" and not perms.add_reactions):
            return "I need Send Messages, Embed Links" + (" and Add Reactions" if style == "reactions" else "") + " in this channel."
        res = await self.bot.db.execute(
            "INSERT INTO polls (guild_id, channel_id, question, options, multi, style, ends_at, creator_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (channel.guild.id, channel.id, question, json.dumps(options), int(multi), style, utils.now_ts() + duration.total_seconds(), author.id))
        row = await self.bot.db.fetchone("SELECT * FROM polls WHERE id = ?", (res.lastrowid,))
        try:
            msg = await channel.send(embed=poll_embed(row, [0] * len(options), 0), view=vote_view(row))
            await self.bot.db.execute("UPDATE polls SET message_id = ? WHERE id = ?", (msg.id, row["id"]))
            if style == "reactions":
                for i in range(len(options)):
                    await msg.add_reaction(NUMBER_EMOJI[i])
        except discord.HTTPException:
            await self.bot.db.execute("DELETE FROM polls WHERE id = ?", (row["id"],))
            raise
        return row

    async def end_poll(self, row: dict) -> None:
        await self.bot.db.execute("UPDATE polls SET ended = 1 WHERE id = ?", (row["id"],))
        row = {**row, "ended": 1}
        options = json.loads(row["options"])
        counts, voters = await tally(self.bot.db, row["id"], len(options))
        channel = self.bot.get_channel(row["channel_id"])
        if channel is None:
            return
        embed = poll_embed(row, counts, voters)
        try:
            msg = await channel.fetch_message(row["message_id"])
            await msg.edit(embed=embed, view=vote_view(row, disabled=True))
            if row["style"] == "reactions":
                await msg.clear_reactions()
            await channel.send(f"📊 The poll **{utils.truncate(row['question'], 150)}** has ended!", reference=msg, embed=embed)
        except discord.HTTPException:
            try:
                await channel.send(embed=embed)
            except discord.HTTPException:
                pass

    @tasks.loop(seconds=5)
    async def checker(self):
        try:
            for row in await self.bot.db.fetchall("SELECT * FROM polls WHERE ended = 0 AND ends_at <= ?", (utils.now_ts(),)):
                try:
                    await self.end_poll(row)
                except Exception:
                    log.exception("Failed to end poll %s", row["id"])
                    await self.bot.db.execute("UPDATE polls SET ended = 1 WHERE id = ?", (row["id"],))
        except Exception:
            log.exception("Poll checker error")

    @checker.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    # --------------------------------------------------------------- commands
    @commands.group(name="poll", invoke_without_command=True, usage='["question" "option 1" "option 2" ...]',
                    help="Quick poll: give a quoted question and options (none = yes/no). Lasts 24h. Use `poll create` for more control.",
                    extras={"examples": ['!poll "Pizza tonight?"', '!poll "Favorite color?" Red Green Blue']})
    @gate("mod_roles", "manage_messages")
    async def poll(self, ctx, question: Optional[str] = None, *options: str):
        if question is None:
            return await ctx.send(embed=utils.command_usage_embed(ctx, ctx.command))
        opts = list(options) or ["Yes", "No"]
        err = await self.make_poll(ctx.channel, ctx.author, question, opts, utils.parse_duration("24h"), False, "buttons")
        if isinstance(err, str):
            await ctx.send(embed=utils.error(err))

    @poll.command(name="create", help="Open a form to create a poll with all options (duration, multiple choice, buttons or reactions).", extras={"examples": ["!poll create"]})
    @gate("mod_roles", "manage_messages")
    async def poll_create(self, ctx):
        view = CreatePollView(self, ctx.author.id)
        view.message = await ctx.send(embed=utils.info("Click the button to design your poll."), view=view)

    @poll.command(name="end", usage="<poll id>", help="End a poll now and show the final results.", extras={"examples": ["!poll end 4"]})
    async def poll_end(self, ctx, poll_id: int):
        row = await self.bot.db.fetchone("SELECT * FROM polls WHERE guild_id = ? AND (id = ? OR message_id = ?)", (ctx.guild.id, poll_id, poll_id))
        if not row:
            return await ctx.send(embed=utils.error("I couldn't find that poll."))
        if row["ended"]:
            return await ctx.send(embed=utils.error("That poll has already ended."))
        if row["creator_id"] != ctx.author.id and not can_use(self.bot, ctx.author, "mod_roles", "manage_messages"):
            return await ctx.send(embed=utils.error("Only the poll's creator or staff can end it."))
        await self.end_poll(row)

    # --------------------------------------------------------- reaction polls
    async def _reaction(self, payload, adding: bool):
        if not payload.guild_id or payload.user_id == self.bot.user.id or str(payload.emoji) not in NUMBER_EMOJI:
            return
        row = await self.bot.db.fetchone("SELECT * FROM polls WHERE message_id = ? AND style = 'reactions' AND ended = 0", (payload.message_id,))
        if not row:
            return
        options = json.loads(row["options"])
        idx = NUMBER_EMOJI.index(str(payload.emoji))
        if idx >= len(options):
            return
        channel = self.bot.get_channel(payload.channel_id)
        if adding:
            if not row["multi"]:
                for r in await self.bot.db.fetchall("SELECT option_index FROM poll_votes WHERE poll_id = ? AND user_id = ? AND option_index != ?", (row["id"], payload.user_id, idx)):
                    try:
                        msg = await channel.fetch_message(payload.message_id)
                        await msg.remove_reaction(NUMBER_EMOJI[r["option_index"]], discord.Object(id=payload.user_id))
                    except discord.HTTPException:
                        pass
                await self.bot.db.execute("DELETE FROM poll_votes WHERE poll_id = ? AND user_id = ?", (row["id"], payload.user_id))
            await self.bot.db.execute("INSERT INTO poll_votes (poll_id, user_id, option_index) VALUES (?, ?, ?) ON CONFLICT DO NOTHING", (row["id"], payload.user_id, idx))
        else:
            await self.bot.db.execute("DELETE FROM poll_votes WHERE poll_id = ? AND user_id = ? AND option_index = ?", (row["id"], payload.user_id, idx))
        counts, voters = await tally(self.bot.db, row["id"], len(options))
        try:
            msg = await channel.fetch_message(payload.message_id)
            await msg.edit(embed=poll_embed(row, counts, voters))
        except discord.HTTPException:
            pass

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload):
        await self._reaction(payload, True)

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload):
        await self._reaction(payload, False)


async def setup(bot):
    await bot.add_cog(Polls(bot))
