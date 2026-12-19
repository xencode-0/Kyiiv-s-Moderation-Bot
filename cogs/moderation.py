import datetime as dt
import logging
from typing import Optional, Union

import discord
from discord.ext import commands, tasks

from core import ui, utils
from core.checks import gate
from core.modactions import ACTION_META, PAST, case_embed

log = logging.getLogger(__name__)
NO_REASON = "No reason provided"


class Moderation(commands.Cog):
    category = "Moderation"
    emoji = "🛡️"
    description = "Kick, ban, mute, warn, purge and review moderation history."

    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.expiry_loop.start()

    async def cog_unload(self):
        self.expiry_loop.cancel()

    # ---------------------------------------------------------------- helpers
    async def _confirm(self, ctx, text: str) -> bool:
        if not self.bot.settings.get(ctx.guild.id, "confirm_actions"):
            return True
        return await ui.confirm(ctx, text)

    async def _blocked(self, ctx, target) -> bool:
        err = self.bot.mod.hierarchy_error(ctx.guild, ctx.author, target)
        if err:
            await ctx.send(embed=utils.error(err))
        return bool(err)

    async def _done(self, ctx, case, target_text: str, verb: Optional[str] = None):
        title, color, emoji = ACTION_META[case["action"]]
        verb = verb or PAST.get(case["action"], case["action"])
        e = discord.Embed(description=f"{emoji} **{target_text}** was {verb}. (Case #{case['case_id']})", color=color)
        e.add_field(name="Reason", value=utils.truncate(case["reason"] or NO_REASON, 1000), inline=False)
        if case.get("expires_at"):
            e.add_field(name="Expires", value=discord.utils.format_dt(utils.from_ts(case["expires_at"]), "R"))
        await ctx.send(embed=e)

    def _default_duration(self, guild_id: int, key: str) -> dt.timedelta:
        try:
            return utils.parse_duration(self.bot.settings.get(guild_id, key))
        except ValueError:
            return dt.timedelta(hours=1)

    # --------------------------------------------------------------- commands
    @commands.command(usage="<user> [reason]", help="Kick a member from the server.", extras={"examples": ["!kick @User Spamming links"]})
    @gate("mod_roles", "kick_members")
    @commands.bot_has_permissions(kick_members=True)
    async def kick(self, ctx, member: discord.Member, *, reason: str = NO_REASON):
        reason = utils.clean_reason(reason)
        if await self._blocked(ctx, member) or not await self._confirm(ctx, f"Kick **{member}**?"):
            return
        case = await self.bot.mod.kick(ctx.guild, member, ctx.author, reason)
        await self._done(ctx, case, str(member))

    @commands.command(usage="<user> [reason]", help="Ban a member (or any user by ID) from the server.", extras={"examples": ["!ban @User Raiding", "!ban 123456789012345678 Ban evasion"]})
    @gate("mod_roles", "ban_members")
    @commands.bot_has_permissions(ban_members=True)
    async def ban(self, ctx, user: Union[discord.Member, discord.User], *, reason: str = NO_REASON):
        reason = utils.clean_reason(reason)
        if await self._blocked(ctx, user) or not await self._confirm(ctx, f"Ban **{user}**?"):
            return
        case = await self.bot.mod.ban(ctx.guild, user, ctx.author, reason)
        await self._done(ctx, case, str(user))

    @commands.command(usage="<user ID> [reason]", help="Unban a user by their ID.", extras={"examples": ["!unban 123456789012345678 Appeal accepted"]})
    @gate("mod_roles", "ban_members")
    @commands.bot_has_permissions(ban_members=True)
    async def unban(self, ctx, user_id: int, *, reason: str = NO_REASON):
        try:
            entry = await ctx.guild.fetch_ban(discord.Object(id=user_id))
        except discord.NotFound:
            return await ctx.send(embed=utils.error("That user isn't banned."))
        case = await self.bot.mod.unban(ctx.guild, entry.user, ctx.author, utils.clean_reason(reason))
        await self._done(ctx, case, str(entry.user))

    @commands.command(usage="<user> [reason]", help="Ban then immediately unban a member to delete their last day of messages.", extras={"examples": ["!softban @User Cleanup spam"]})
    @gate("mod_roles", "ban_members")
    @commands.bot_has_permissions(ban_members=True)
    async def softban(self, ctx, member: discord.Member, *, reason: str = NO_REASON):
        reason = utils.clean_reason(reason)
        if await self._blocked(ctx, member) or not await self._confirm(ctx, f"Softban **{member}**? This deletes their last 24h of messages and kicks them."):
            return
        case = await self.bot.mod.softban(ctx.guild, member, ctx.author, reason)
        await self._done(ctx, case, str(member))

    @commands.command(usage="<user> [duration] [reason]", help="Mute a member with the Muted role (created automatically). Default duration is configurable.", extras={"examples": ["!mute @User 1h Cool off", "!mute @User Spamming"]})
    @gate("mod_roles", "moderate_members")
    @commands.bot_has_permissions(manage_roles=True)
    async def mute(self, ctx, member: discord.Member, duration: Optional[utils.Duration] = None, *, reason: str = NO_REASON):
        if await self._blocked(ctx, member):
            return
        duration = duration or self._default_duration(ctx.guild.id, "default_mute_duration")
        case = await self.bot.mod.mute(ctx.guild, member, ctx.author, utils.clean_reason(reason), duration)
        await self._done(ctx, case, str(member))

    @commands.command(usage="<user> [reason]", help="Remove a mute from a member.", extras={"examples": ["!unmute @User"]})
    @gate("mod_roles", "moderate_members")
    @commands.bot_has_permissions(manage_roles=True)
    async def unmute(self, ctx, member: discord.Member, *, reason: str = NO_REASON):
        if await self._blocked(ctx, member):
            return
        case = await self.bot.mod.unmute(ctx.guild, member, ctx.author, utils.clean_reason(reason))
        await self._done(ctx, case, str(member))

    @commands.command(usage="<user> [duration] [reason]", help="Time a member out using Discord's native timeout (max 28 days).", extras={"examples": ["!timeout @User 30m Heated argument"]})
    @gate("mod_roles", "moderate_members")
    @commands.bot_has_permissions(moderate_members=True)
    async def timeout(self, ctx, member: discord.Member, duration: Optional[utils.Duration] = None, *, reason: str = NO_REASON):
        if await self._blocked(ctx, member):
            return
        duration = duration or self._default_duration(ctx.guild.id, "default_timeout_duration")
        case = await self.bot.mod.timeout(ctx.guild, member, ctx.author, utils.clean_reason(reason), duration)
        await self._done(ctx, case, str(member))

    @commands.command(usage="<user> [reason]", help="Remove a timeout from a member.", extras={"examples": ["!untimeout @User"]})
    @gate("mod_roles", "moderate_members")
    @commands.bot_has_permissions(moderate_members=True)
    async def untimeout(self, ctx, member: discord.Member, *, reason: str = NO_REASON):
        if await self._blocked(ctx, member):
            return
        case = await self.bot.mod.untimeout(ctx.guild, member, ctx.author, utils.clean_reason(reason))
        await self._done(ctx, case, str(member))

    @commands.command(usage="<user> [reason]", help="Warn a member. Warnings can trigger automatic punishments (see `!config warnaction`).", extras={"examples": ["!warn @User Please keep chat civil"]})
    @gate("mod_roles", "moderate_members")
    async def warn(self, ctx, member: discord.Member, *, reason: str = NO_REASON):
        if await self._blocked(ctx, member):
            return
        case = await self.bot.mod.warn(ctx.guild, member, ctx.author, utils.clean_reason(reason))
        count = await self.bot.mod.active_warn_count(ctx.guild.id, member.id)
        await self._done(ctx, case, f"{member} (now {count} warning{'s' if count != 1 else ''})")

    @commands.command(usage="[user]", help="Show a member's active warnings.", extras={"examples": ["!warnings @User"]})
    @gate("mod_roles", "moderate_members")
    async def warnings(self, ctx, user: Union[discord.Member, discord.User]):
        rows = await self.bot.db.fetchall(
            "SELECT * FROM cases WHERE guild_id = ? AND user_id = ? AND action = 'warn' AND active = 1 ORDER BY case_id DESC",
            (ctx.guild.id, user.id))
        lines = [f"**#{r['case_id']}** • {discord.utils.format_dt(utils.from_ts(r['created_at']), 'd')} • <@{r['moderator_id']}>\n{utils.truncate(r['reason'], 150)}" for r in rows]
        await ui.send_pages(ctx, ui.paginate_lines(lines, title=f"Warnings for {user}", color=utils.WARNING, per_page=6, empty="This user has no active warnings."))

    @commands.command(usage="<user>", help="Clear all active warnings for a member (history is kept).", extras={"examples": ["!clearwarns @User"]})
    @gate("mod_roles", "kick_members")
    async def clearwarns(self, ctx, user: Union[discord.Member, discord.User]):
        count = await self.bot.mod.active_warn_count(ctx.guild.id, user.id)
        if not count:
            return await ctx.send(embed=utils.info("That user has no active warnings."))
        if not await self._confirm(ctx, f"Clear **{count}** warning(s) for **{user}**?"):
            return
        await self.bot.mod.deactivate(ctx.guild.id, user.id, "warn")
        case = await self.bot.mod.record(ctx.guild, user.id, ctx.author.id, "clearwarns", f"Cleared {count} warning(s)")
        await self._done(ctx, case, str(user), f"cleared of {count} warning(s)")

    @commands.command(usage="<amount> [user]", help="Delete recent messages (1-500, pinned messages are skipped). Optionally only from one user.", extras={"examples": ["!purge 50", "!purge 100 @User"]})
    @gate("mod_roles", "manage_messages")
    @commands.bot_has_permissions(manage_messages=True, read_message_history=True)
    async def purge(self, ctx, amount: int, member: Optional[discord.Member] = None):
        if not 1 <= amount <= 500:
            return await ctx.send(embed=utils.error("Amount must be between 1 and 500."))
        if amount >= 25 and not await self._confirm(ctx, f"Delete up to **{amount}** messages in {ctx.channel.mention}?"):
            return
        check = lambda m: not m.pinned and (member is None or m.author.id == member.id)
        deleted = await ctx.channel.purge(limit=amount, check=check, before=ctx.message, reason=f"Purge by {ctx.author}")
        try:
            await ctx.message.delete()
        except discord.HTTPException:
            pass
        extra = f"{len(deleted)} message(s) in #{ctx.channel.name}" + (f" from {member}" if member else "")
        await self.bot.mod.record(ctx.guild, member.id if member else 0, ctx.author.id, "purge", "Bulk message deletion", extra=extra)
        await ctx.send(embed=utils.success(f"Deleted **{len(deleted)}** message(s)."), delete_after=5)

    @commands.command(usage="<seconds> [channel]", help="Set channel slowmode (0 disables, max 21600).", extras={"examples": ["!slowmode 10", "!slowmode 0 #general"]})
    @gate("mod_roles", "manage_channels")
    @commands.bot_has_permissions(manage_channels=True)
    async def slowmode(self, ctx, seconds: int, channel: Optional[discord.TextChannel] = None):
        channel = channel or ctx.channel
        if not isinstance(channel, discord.TextChannel):
            return await ctx.send(embed=utils.error("Slowmode only works in text channels."))
        if not 0 <= seconds <= 21600:
            return await ctx.send(embed=utils.error("Seconds must be between 0 and 21600."))
        await channel.edit(slowmode_delay=seconds, reason=f"Slowmode by {ctx.author}")
        await self.bot.mod.record(ctx.guild, 0, ctx.author.id, "slowmode", f"Set to {seconds}s", extra=f"#{channel.name}")
        await ctx.send(embed=utils.success(f"Slowmode in {channel.mention} is now **{seconds}s**." if seconds else f"Slowmode disabled in {channel.mention}."))

    @commands.command(usage="[channel] [reason]", help="Stop @everyone from sending messages in a channel.", extras={"examples": ["!lock", "!lock #general Raid in progress"]})
    @gate("mod_roles", "manage_channels")
    @commands.bot_has_permissions(manage_roles=True, manage_channels=True)
    async def lock(self, ctx, channel: Optional[discord.TextChannel] = None, *, reason: str = NO_REASON):
        channel = channel or ctx.channel
        if not isinstance(channel, discord.TextChannel):
            return await ctx.send(embed=utils.error("Only text channels can be locked."))
        ow = channel.overwrites_for(ctx.guild.default_role)
        ow.send_messages = False
        ow.send_messages_in_threads = False
        await channel.set_permissions(ctx.guild.default_role, overwrite=ow, reason=self.bot.mod.audit_reason(ctx.author, reason))
        await self.bot.mod.record(ctx.guild, 0, ctx.author.id, "lock", utils.clean_reason(reason), extra=f"#{channel.name}")
        await ctx.send(embed=utils.success(f"🔒 {channel.mention} is now locked."))

    @commands.command(usage="[channel] [reason]", help="Allow @everyone to send messages in a channel again.", extras={"examples": ["!unlock", "!unlock #general"]})
    @gate("mod_roles", "manage_channels")
    @commands.bot_has_permissions(manage_roles=True, manage_channels=True)
    async def unlock(self, ctx, channel: Optional[discord.TextChannel] = None, *, reason: str = NO_REASON):
        channel = channel or ctx.channel
        if not isinstance(channel, discord.TextChannel):
            return await ctx.send(embed=utils.error("Only text channels can be unlocked."))
        ow = channel.overwrites_for(ctx.guild.default_role)
        ow.send_messages = None
        ow.send_messages_in_threads = None
        await channel.set_permissions(ctx.guild.default_role, overwrite=None if ow.is_empty() else ow, reason=self.bot.mod.audit_reason(ctx.author, reason))
        await self.bot.mod.record(ctx.guild, 0, ctx.author.id, "unlock", utils.clean_reason(reason), extra=f"#{channel.name}")
        await ctx.send(embed=utils.success(f"🔓 {channel.mention} is now unlocked."))

    @commands.command(usage="<user> [nickname]", help="Change a member's nickname. Leave the nickname empty to reset it.", extras={"examples": ["!nickname @User Cool Name", "!nickname @User"]})
    @gate("mod_roles", "manage_nicknames")
    @commands.bot_has_permissions(manage_nicknames=True)
    async def nickname(self, ctx, member: discord.Member, *, nickname: Optional[str] = None):
        if nickname and len(nickname) > 32:
            return await ctx.send(embed=utils.error("Nicknames can be at most 32 characters."))
        if await self._blocked(ctx, member):
            return
        case = await self.bot.mod.nickname(ctx.guild, member, ctx.author, nickname)
        await self._done(ctx, case, str(member), "renamed" if nickname else "had their nickname reset")

    @commands.command(usage="[user]", help="Show a user's moderation history, or the latest server cases if no user is given.", extras={"examples": ["!modlogs @User", "!modlogs"]})
    @gate("mod_roles", "moderate_members")
    async def modlogs(self, ctx, user: Optional[Union[discord.Member, discord.User]] = None):
        if user:
            rows = await self.bot.db.fetchall("SELECT * FROM cases WHERE guild_id = ? AND user_id = ? ORDER BY case_id DESC LIMIT 200", (ctx.guild.id, user.id))
            title = f"Moderation history • {user}"
        else:
            rows = await self.bot.db.fetchall("SELECT * FROM cases WHERE guild_id = ? ORDER BY case_id DESC LIMIT 100", (ctx.guild.id,))
            title = "Latest moderation cases"
        lines = []
        for r in rows:
            _, _, emoji = ACTION_META.get(r["action"], ("", 0, "📌"))
            who = f" • <@{r['user_id']}>" if (r["user_id"] and not user) else ""
            lines.append(f"{emoji} **#{r['case_id']}** `{r['action']}`{who} • {discord.utils.format_dt(utils.from_ts(r['created_at']), 'd')} • <@{r['moderator_id']}>\n└ {utils.truncate(r['reason'], 110)}")
        await ui.send_pages(ctx, ui.paginate_lines(lines, title=title, per_page=6, empty="No moderation history found."))

    @commands.command(usage="<case number>", help="Show the details of a single moderation case.", extras={"examples": ["!case 12"]})
    @gate("mod_roles", "moderate_members")
    async def case(self, ctx, number: int):
        row = await self.bot.db.fetchone("SELECT * FROM cases WHERE guild_id = ? AND case_id = ?", (ctx.guild.id, number))
        if not row:
            return await ctx.send(embed=utils.error(f"Case #{number} doesn't exist."))
        await ctx.send(embed=case_embed(row))

    # -------------------------------------------------------------- listeners
    @commands.Cog.listener()
    async def on_member_join(self, member):
        row = await self.bot.db.fetchone(
            "SELECT 1 AS x FROM cases WHERE guild_id = ? AND user_id = ? AND action = 'mute' AND active = 1 AND expires_at > ?",
            (member.guild.id, member.id, utils.now_ts()))
        if not row:
            return
        role = await self.bot.mod.get_muted_role(member.guild, create=False)
        if role and role < member.guild.me.top_role:
            try:
                await member.add_roles(role, reason="Re-applying active mute")
            except discord.HTTPException:
                pass

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel):
        role = await self.bot.mod.get_muted_role(channel.guild, create=False)
        if role is None:
            return
        try:
            voice = isinstance(channel, (discord.VoiceChannel, discord.StageChannel))
            ow = discord.PermissionOverwrite(speak=False, send_messages=False, add_reactions=False) if voice else \
                discord.PermissionOverwrite(send_messages=False, add_reactions=False, send_messages_in_threads=False)
            await channel.set_permissions(role, overwrite=ow, reason="Apply Muted role")
        except discord.HTTPException:
            pass

    @tasks.loop(seconds=30)
    async def expiry_loop(self):
        try:
            now = utils.now_ts()
            await self.bot.db.execute("UPDATE cases SET active = 0 WHERE action = 'timeout' AND active = 1 AND expires_at <= ?", (now,))
            rows = await self.bot.db.fetchall("SELECT * FROM cases WHERE action = 'mute' AND active = 1 AND expires_at IS NOT NULL AND expires_at <= ?", (now,))
            for row in rows:
                guild = self.bot.get_guild(row["guild_id"])
                if guild is None:
                    continue
                try:
                    member = guild.get_member(row["user_id"])
                    if member:
                        await self.bot.mod.unmute(guild, member, guild.me, "Mute expired")
                    else:
                        await self.bot.mod.deactivate(guild.id, row["user_id"], "mute")
                except discord.HTTPException:
                    log.warning("Couldn't auto-unmute %s in %s", row["user_id"], guild.id)
                    await self.bot.mod.deactivate(guild.id, row["user_id"], "mute")
        except Exception:
            log.exception("Error in mute expiry loop")

    @expiry_loop.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(Moderation(bot))
