import asyncio
import logging
import time
from typing import Optional

import discord
from discord.ext import commands, tasks

from core import ui, utils

log = logging.getLogger(__name__)
INVITE_PERMS = discord.Permissions(
    kick_members=True, ban_members=True, manage_channels=True, manage_guild=True, view_audit_log=True,
    manage_roles=True, manage_nicknames=True, moderate_members=True, manage_messages=True,
    view_channel=True, send_messages=True, send_messages_in_threads=True, embed_links=True,
    attach_files=True, read_message_history=True, add_reactions=True, use_external_emojis=True)


class Utility(commands.Cog):
    category = "Utility"
    emoji = "🧰"
    description = "Ping, uptime, invite, reminders, AFK and translation."

    def __init__(self, bot):
        self.bot = bot
        self.afk_cache = {}  # (guild_id, user_id) -> reason

    async def cog_load(self):
        for r in await self.bot.db.fetchall("SELECT guild_id, user_id, reason FROM afk"):
            self.afk_cache[(r["guild_id"], r["user_id"])] = r["reason"]
        self.reminder_loop.start()

    async def cog_unload(self):
        self.reminder_loop.cancel()

    @commands.command(help="Check the bot's latency.", extras={"examples": ["!ping"]})
    async def ping(self, ctx):
        start = time.perf_counter()
        msg = await ctx.send(embed=utils.info("Pinging…"))
        api = (time.perf_counter() - start) * 1000
        await msg.edit(embed=discord.Embed(title="🏓 Pong!", description=f"Gateway: **{round(self.bot.latency * 1000)} ms**\nAPI round-trip: **{round(api)} ms**", color=utils.SUCCESS))

    @commands.command(help="Show how long the bot has been online.", extras={"examples": ["!uptime"]})
    async def uptime(self, ctx):
        await ctx.send(embed=utils.info(f"Online for **{utils.format_duration(time.time() - self.bot.started_at)}** "
                                        f"(since {discord.utils.format_dt(utils.from_ts(self.bot.started_at), 'f')})."))

    @commands.command(help="Get a link to invite the bot to another server.", extras={"examples": ["!invite"]})
    async def invite(self, ctx):
        url = discord.utils.oauth_url(self.bot.user.id, permissions=INVITE_PERMS, scopes=("bot", "applications.commands"))
        view = discord.ui.View()
        view.add_item(discord.ui.Button(label="Invite me", url=url, emoji="➕"))
        await ctx.send(embed=utils.info("Use the button below to add me to a server."), view=view)

    # ---------------------------------------------------------------- reminders
    @commands.group(name="remind", aliases=["reminder", "remindme"], invoke_without_command=True, usage="<duration> <message>",
                    help="Set a reminder. I'll ping you here when it's time.", extras={"examples": ["!remind 2h Check the oven", "!remind list"]})
    async def remind(self, ctx, duration: utils.Duration, *, message: str):
        if len(message) > 500:
            return await ctx.send(embed=utils.error("Reminders can be at most 500 characters."))
        if await self.bot.db.fetchval("SELECT COUNT(*) FROM reminders WHERE user_id = ?", (ctx.author.id,), 0) >= 25:
            return await ctx.send(embed=utils.error("You already have 25 active reminders."))
        when = utils.now_ts() + duration.total_seconds()
        res = await self.bot.db.execute("INSERT INTO reminders (user_id, guild_id, channel_id, message, remind_at, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                                        (ctx.author.id, ctx.guild.id, ctx.channel.id, message, when, utils.now_ts()))
        await ctx.send(embed=utils.success(f"I'll remind you {discord.utils.format_dt(utils.from_ts(when), 'R')} (ID `{res.lastrowid}`)."))

    @remind.command(name="list", help="Show your active reminders.")
    async def remind_list(self, ctx):
        rows = await self.bot.db.fetchall("SELECT * FROM reminders WHERE user_id = ? ORDER BY remind_at", (ctx.author.id,))
        lines = [f"`{r['id']}` • {discord.utils.format_dt(utils.from_ts(r['remind_at']), 'R')} • {utils.truncate(r['message'], 80)}" for r in rows]
        await ui.send_pages(ctx, ui.paginate_lines(lines, title="⏰ Your reminders", empty="You have no active reminders."))

    @remind.command(name="cancel", aliases=["delete"], usage="<id>", help="Cancel one of your reminders.")
    async def remind_cancel(self, ctx, reminder_id: int):
        res = await self.bot.db.execute("DELETE FROM reminders WHERE id = ? AND user_id = ?", (reminder_id, ctx.author.id))
        await ctx.send(embed=utils.success("Reminder cancelled.") if res.rowcount else utils.error("You have no reminder with that ID."))

    @tasks.loop(seconds=10)
    async def reminder_loop(self):
        try:
            for r in await self.bot.db.fetchall("SELECT * FROM reminders WHERE remind_at <= ?", (utils.now_ts(),)):
                await self.bot.db.execute("DELETE FROM reminders WHERE id = ?", (r["id"],))
                e = discord.Embed(title="⏰ Reminder", description=utils.truncate(r["message"], 2000), color=utils.BRAND)
                e.set_footer(text=f"Set {utils.format_duration(utils.now_ts() - r['created_at'])} ago")
                channel = self.bot.get_channel(r["channel_id"])
                try:
                    if channel is None:
                        raise discord.NotFound
                    await channel.send(f"<@{r['user_id']}>", embed=e, allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=r["user_id"])]))
                except (discord.HTTPException, AttributeError):
                    user = self.bot.get_user(r["user_id"])
                    if user:
                        try:
                            await user.send(embed=e)
                        except discord.HTTPException:
                            pass
        except Exception:
            log.exception("Reminder loop error")

    @reminder_loop.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    # --------------------------------------------------------------------- afk
    @commands.command(usage="[reason]", help="Mark yourself as AFK. I'll tell people who mention you.", extras={"examples": ["!afk Lunch break"]})
    async def afk(self, ctx, *, reason: str = "AFK"):
        reason = utils.truncate(discord.utils.escape_mentions(reason), 150)
        await self.bot.db.execute("INSERT INTO afk (guild_id, user_id, reason, since) VALUES (?, ?, ?, ?) ON CONFLICT (guild_id, user_id) DO UPDATE SET reason = excluded.reason, since = excluded.since",
                                  (ctx.guild.id, ctx.author.id, reason, utils.now_ts()))
        self.afk_cache[(ctx.guild.id, ctx.author.id)] = reason
        await ctx.send(embed=utils.success(f"{ctx.author.mention} is now AFK: {reason}"))

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author.bot or not message.guild or not self.afk_cache:
            return
        key = (message.guild.id, message.author.id)
        ctx_prefix = self.bot.settings.get(message.guild.id, "prefix")
        if key in self.afk_cache and not message.content.lower().startswith(ctx_prefix + "afk"):
            row = await self.bot.db.fetchone("SELECT since FROM afk WHERE guild_id = ? AND user_id = ?", (key[0], key[1]))
            self.afk_cache.pop(key, None)
            await self.bot.db.execute("DELETE FROM afk WHERE guild_id = ? AND user_id = ?", key)
            took = f" You were away for {utils.format_duration(utils.now_ts() - row['since'])}." if row else ""
            try:
                await message.channel.send(embed=utils.info(f"Welcome back {message.author.mention}, I removed your AFK status.{took}"), delete_after=10)
            except discord.HTTPException:
                pass
            return
        notes = []
        for user in message.mentions[:5]:
            reason = self.afk_cache.get((message.guild.id, user.id))
            if reason is not None and user.id != message.author.id:
                notes.append(f"💤 **{user.display_name}** is AFK: {reason}")
        if notes:
            try:
                await message.reply("\n".join(notes), mention_author=False, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass

    # --------------------------------------------------------------- translate
    @commands.command(usage="<language> [text]", help="Translate text (or the message you reply to) into a language.", extras={"examples": ["!translate spanish Good morning", "!translate fr  (while replying to a message)"]})
    @commands.cooldown(2, 10, commands.BucketType.user)
    async def translate(self, ctx, language: str, *, text: Optional[str] = None):
        if not text and ctx.message.reference:
            ref = ctx.message.reference.resolved or await ctx.channel.fetch_message(ctx.message.reference.message_id)
            text = getattr(ref, "content", None)
        if not text:
            return await ctx.send(embed=utils.error("Give me some text, or reply to a message."))
        if len(text) > 2000:
            return await ctx.send(embed=utils.error("Text is limited to 2000 characters."))
        try:
            from deep_translator import GoogleTranslator
        except ImportError:
            return await ctx.send(embed=utils.error("Translation needs the `deep-translator` package. Run `pip install -r requirements.txt`."))
        langs = GoogleTranslator().get_supported_languages(as_dict=True)  # name -> code
        key = language.lower()
        code = langs.get(key) or (key if key in langs.values() else None)
        if code is None:
            sample = ", ".join(sorted(langs)[:25])
            return await ctx.send(embed=utils.error(f"Unknown language `{utils.truncate(language, 30)}`. Try a name or code like `spanish`, `fr`, `ja`.\nExamples: {sample}…"))
        loop = asyncio.get_running_loop()
        try:
            result = await asyncio.wait_for(loop.run_in_executor(None, lambda: GoogleTranslator(source="auto", target=code).translate(text)), timeout=15)
        except Exception:
            log.warning("Translation failed", exc_info=True)
            return await ctx.send(embed=utils.error("The translation service isn't responding right now. Try again later."))
        e = discord.Embed(title=f"🌐 Translation → {language.title()}", color=utils.BRAND)
        e.add_field(name="Original", value=utils.truncate(text, 1000), inline=False)
        e.add_field(name="Translated", value=utils.truncate(result or "(empty)", 1000), inline=False)
        await ctx.send(embed=e, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(Utility(bot))
