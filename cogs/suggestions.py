import logging
from typing import Optional

import discord
from discord.ext import commands

from core import ui, utils
from core.checks import gate, is_staff

log = logging.getLogger(__name__)
STATUS = {"pending": ("⏳ Pending", utils.BRAND), "approved": ("✅ Approved", utils.SUCCESS),
          "denied": ("❌ Denied", utils.ERROR), "considering": ("🤔 Under consideration", utils.WARNING)}
ACTION_TO_STATUS = {"approve": "approved", "deny": "denied", "consider": "considering"}


async def build(bot, row: dict):
    votes = await bot.db.fetchall("SELECT vote, COUNT(*) AS c FROM suggestion_votes WHERE suggestion_id = ? GROUP BY vote", (row["id"],))
    up = next((v["c"] for v in votes if v["vote"] == 1), 0)
    down = next((v["c"] for v in votes if v["vote"] == -1), 0)
    label, color = STATUS[row["status"]]
    e = discord.Embed(title=f"Suggestion #{row['number']}", description=utils.truncate(row["content"], 4000), color=color, timestamp=utils.from_ts(row["created_at"]))
    e.add_field(name="Status", value=label)
    e.add_field(name="Votes", value=f"👍 {up} • 👎 {down}")
    e.add_field(name="Submitted by", value=f"<@{row['user_id']}>")
    if row["staff_id"] and row["status"] != "pending":
        e.add_field(name=f"Response from staff (<@{row['staff_id']}>)", value=utils.truncate(row["staff_note"] or "No comment.", 1000), inline=False)
    view = discord.ui.View(timeout=None)
    view.add_item(VoteButton(row["id"], "up", up))
    view.add_item(VoteButton(row["id"], "down", down))
    for act, style in (("approve", discord.ButtonStyle.success), ("consider", discord.ButtonStyle.secondary), ("deny", discord.ButtonStyle.danger)):
        view.add_item(StaffButton(row["id"], act))
    return e, view


class VoteButton(discord.ui.DynamicItem[discord.ui.Button], template=r"sg:vote:(?P<id>\d+):(?P<dir>up|down)"):
    on_error = ui.dynamic_on_error

    def __init__(self, sid: int, direction: str, count: int = 0):
        super().__init__(discord.ui.Button(label=str(count), emoji="👍" if direction == "up" else "👎", style=discord.ButtonStyle.secondary, custom_id=f"sg:vote:{sid}:{direction}", row=0))
        self.sid, self.direction = sid, direction

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(int(match["id"]), match["dir"])

    async def callback(self, interaction: discord.Interaction):
        bot = interaction.client
        row = await bot.db.fetchone("SELECT * FROM suggestions WHERE id = ?", (self.sid,))
        if not row:
            return await interaction.response.send_message(embed=utils.error("That suggestion no longer exists."), ephemeral=True)
        if row["status"] in ("approved", "denied"):
            return await interaction.response.send_message(embed=utils.error("Voting is closed for this suggestion."), ephemeral=True)
        vote = 1 if self.direction == "up" else -1
        existing = await bot.db.fetchone("SELECT vote FROM suggestion_votes WHERE suggestion_id = ? AND user_id = ?", (self.sid, interaction.user.id))
        if existing and existing["vote"] == vote:
            await bot.db.execute("DELETE FROM suggestion_votes WHERE suggestion_id = ? AND user_id = ?", (self.sid, interaction.user.id))
        else:
            await bot.db.execute("INSERT INTO suggestion_votes (suggestion_id, user_id, vote) VALUES (?, ?, ?) ON CONFLICT (suggestion_id, user_id) DO UPDATE SET vote = excluded.vote", (self.sid, interaction.user.id, vote))
        embed, view = await build(bot, row)
        await interaction.response.edit_message(embed=embed, view=view)


class StaffButton(discord.ui.DynamicItem[discord.ui.Button], template=r"sg:staff:(?P<id>\d+):(?P<act>approve|deny|consider)"):
    on_error = ui.dynamic_on_error

    def __init__(self, sid: int, action: str):
        label = {"approve": "Approve", "deny": "Deny", "consider": "Consider"}[action]
        style = {"approve": discord.ButtonStyle.success, "deny": discord.ButtonStyle.danger, "consider": discord.ButtonStyle.secondary}[action]
        super().__init__(discord.ui.Button(label=label, style=style, custom_id=f"sg:staff:{sid}:{action}", row=1))
        self.sid, self.action = sid, action

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(int(match["id"]), match["act"])

    async def callback(self, interaction: discord.Interaction):
        bot = interaction.client
        if not isinstance(interaction.user, discord.Member) or not is_staff(bot, interaction.user):
            return await interaction.response.send_message(embed=utils.error("Only staff can do that."), ephemeral=True)
        async def on_submit(inter, values):
            await inter.response.defer(ephemeral=True)
            ok = await bot.get_cog("Suggestions").set_status(inter.guild, self.sid, ACTION_TO_STATUS[self.action], inter.user, values["note"] or None)
            await inter.followup.send(embed=utils.success("Updated.") if ok else utils.error("Couldn't update that suggestion."), ephemeral=True)
        specs = [{"key": "note", "label": "Comment for the author (optional)", "required": False, "style": discord.TextStyle.paragraph, "max_length": 800}]
        await interaction.response.send_modal(ui.FieldsModal(f"{self.action.title()} suggestion", specs, on_submit))


class NewSuggestionButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Submit a suggestion", emoji="💡", style=discord.ButtonStyle.primary, custom_id="sg:new")

    async def callback(self, interaction: discord.Interaction):
        async def on_submit(inter, values):
            await inter.response.defer(ephemeral=True)
            res = await inter.client.get_cog("Suggestions").submit(inter.guild, inter.user, values["text"])
            await inter.followup.send(embed=utils.success(f"Your suggestion was posted: {res.jump_url}") if isinstance(res, discord.Message) else utils.error(res), ephemeral=True)
        specs = [{"key": "text", "label": "Your suggestion", "style": discord.TextStyle.paragraph, "max_length": 1500}]
        await interaction.response.send_modal(ui.FieldsModal("New suggestion", specs, on_submit))


class SuggestPanel(ui.SafeView):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(NewSuggestionButton())


class Suggestions(commands.Cog):
    category = "Suggestions"
    emoji = "💡"
    description = "Collect community suggestions with voting and staff review."

    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_dynamic_items(VoteButton, StaffButton)
        self.bot.add_view(SuggestPanel())

    async def submit(self, guild, user, text: str):
        cid = self.bot.settings.get(guild.id, "suggestion_channel")
        channel = guild.get_channel(cid) if cid else None
        if channel is None:
            return "No suggestion channel is configured. An admin can set one with `config suggestions #channel`."
        perms = channel.permissions_for(guild.me)
        if not (perms.send_messages and perms.embed_links):
            return f"I can't post in {channel.mention}."
        text = text.strip()
        if len(text) < 5:
            return "Suggestions must be at least 5 characters."
        res = await self.bot.db.execute(
            "INSERT INTO suggestions (guild_id, number, user_id, content, created_at) "
            "VALUES (?, (SELECT COALESCE(MAX(number), 0) + 1 FROM suggestions WHERE guild_id = ?), ?, ?, ?)",
            (guild.id, guild.id, user.id, text[:1500], utils.now_ts()))
        row = await self.bot.db.fetchone("SELECT * FROM suggestions WHERE id = ?", (res.lastrowid,))
        embed, view = await build(self.bot, row)
        embed.set_author(name=str(user), icon_url=user.display_avatar.url)
        msg = await channel.send(embed=embed, view=view)
        await self.bot.db.execute("UPDATE suggestions SET channel_id = ?, message_id = ? WHERE id = ?", (channel.id, msg.id, row["id"]))
        return msg

    async def set_status(self, guild, ref: int, status: str, staff, note: Optional[str], *, by_number: bool = False) -> bool:
        col = "number" if by_number else "id"
        row = await self.bot.db.fetchone(f"SELECT * FROM suggestions WHERE guild_id = ? AND {col} = ?", (guild.id, ref))
        if not row:
            return False
        await self.bot.db.execute("UPDATE suggestions SET status = ?, staff_id = ?, staff_note = ? WHERE id = ?", (status, staff.id, utils.truncate(note, 800) if note else None, row["id"]))
        row = await self.bot.db.fetchone("SELECT * FROM suggestions WHERE id = ?", (row["id"],))
        channel = guild.get_channel(row["channel_id"]) if row["channel_id"] else None
        if channel:
            try:
                msg = await channel.fetch_message(row["message_id"])
                embed, view = await build(self.bot, row)
                author = guild.get_member(row["user_id"])
                if author:
                    embed.set_author(name=str(author), icon_url=author.display_avatar.url)
                await msg.edit(embed=embed, view=view)
            except discord.HTTPException:
                pass
        user = guild.get_member(row["user_id"])
        if user and status != "pending":
            try:
                await user.send(embed=discord.Embed(title=f"Your suggestion #{row['number']} in {guild.name}: {STATUS[status][0]}", description=utils.truncate(row["content"], 1000) + (f"\n\n**Staff comment:** {note}" if note else ""), color=STATUS[status][1]))
            except discord.HTTPException:
                pass
        return True

    # --------------------------------------------------------------- commands
    @commands.command(usage="<suggestion>", help="Submit a suggestion to the server's suggestion channel.", extras={"examples": ["!suggest Add a music channel"]})
    @commands.cooldown(1, 30, commands.BucketType.user)
    async def suggest(self, ctx, *, suggestion: str):
        res = await self.submit(ctx.guild, ctx.author, suggestion)
        if isinstance(res, str):
            ctx.command.reset_cooldown(ctx)
            return await ctx.send(embed=utils.error(res))
        await ctx.send(embed=utils.success(f"Suggestion posted: {res.jump_url}"))

    @commands.command(name="suggestionpanel", aliases=["suggestpanel"], help="Post a panel with a button that lets members submit suggestions through a form.", extras={"examples": ["!suggestionpanel"]})
    @gate("mod_roles", "manage_guild")
    async def suggestion_panel(self, ctx):
        e = discord.Embed(title="💡 Have an idea?", description="Click the button below to submit a suggestion. Everyone can vote on it and staff will review it.", color=utils.BRAND)
        await ctx.send(embed=e, view=SuggestPanel())

    @commands.command(name="suggestions", usage="[pending|approved|denied|considering]", help="List suggestions, optionally filtered by status.", extras={"examples": ["!suggestions pending"]})
    async def suggestions(self, ctx, status: Optional[str] = None):
        if status and status.lower() not in STATUS:
            return await ctx.send(embed=utils.error("Status must be one of: " + ", ".join(STATUS)))
        q, args = "SELECT * FROM suggestions WHERE guild_id = ?", [ctx.guild.id]
        if status:
            q, args = q + " AND status = ?", args + [status.lower()]
        rows = await self.bot.db.fetchall(q + " ORDER BY number DESC LIMIT 100", args)
        lines = []
        for r in rows:
            link = f"https://discord.com/channels/{ctx.guild.id}/{r['channel_id']}/{r['message_id']}" if r["message_id"] else ""
            lines.append(f"{STATUS[r['status']][0].split()[0]} **[#{r['number']}]({link})** {utils.truncate(r['content'], 80)}")
        await ui.send_pages(ctx, ui.paginate_lines(lines, title="💡 Suggestions", empty="No suggestions found."))

    async def _review(self, ctx, number: int, status: str, note: Optional[str]):
        ok = await self.set_status(ctx.guild, number, status, ctx.author, note, by_number=True)
        await ctx.send(embed=utils.success(f"Suggestion #{number} marked as **{STATUS[status][0]}**.") if ok else utils.error(f"Suggestion #{number} doesn't exist."))

    @commands.command(usage="<number> [comment]", help="Approve a suggestion.", extras={"examples": ["!approve 12 Coming next week!"]})
    @gate("mod_roles", "manage_messages")
    async def approve(self, ctx, number: int, *, comment: Optional[str] = None):
        await self._review(ctx, number, "approved", comment)

    @commands.command(usage="<number> [comment]", help="Deny a suggestion.", extras={"examples": ["!deny 12 Out of scope"]})
    @gate("mod_roles", "manage_messages")
    async def deny(self, ctx, number: int, *, comment: Optional[str] = None):
        await self._review(ctx, number, "denied", comment)

    @commands.command(usage="<number> [comment]", help="Mark a suggestion as under consideration.", extras={"examples": ["!consider 12 We're discussing it"]})
    @gate("mod_roles", "manage_messages")
    async def consider(self, ctx, number: int, *, comment: Optional[str] = None):
        await self._review(ctx, number, "considering", comment)

    @commands.command(name="suggestionstatus", usage="<number>", help="Check the status of a suggestion.", extras={"examples": ["!suggestionstatus 12"]})
    async def suggestion_status(self, ctx, number: int):
        row = await self.bot.db.fetchone("SELECT * FROM suggestions WHERE guild_id = ? AND number = ?", (ctx.guild.id, number))
        if not row:
            return await ctx.send(embed=utils.error(f"Suggestion #{number} doesn't exist."))
        embed, _ = await build(self.bot, row)
        if row["message_id"]:
            embed.add_field(name="Link", value=f"[Jump to suggestion](https://discord.com/channels/{ctx.guild.id}/{row['channel_id']}/{row['message_id']})", inline=False)
        await ctx.send(embed=embed)


async def setup(bot):
    await bot.add_cog(Suggestions(bot))
