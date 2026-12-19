"""Central moderation logic shared by commands, automod and warning thresholds."""
import datetime as dt
import logging
from typing import Optional, Union

import discord

from core import utils

log = logging.getLogger(__name__)

ACTION_META = {
    "warn": ("Warning", 0xFEE75C, "⚠️"), "mute": ("Mute", 0xE67E22, "🔇"), "unmute": ("Unmute", 0x57F287, "🔊"),
    "timeout": ("Timeout", 0xE67E22, "⏳"), "untimeout": ("Timeout Removed", 0x57F287, "✅"),
    "kick": ("Kick", 0xE74C3C, "👢"), "ban": ("Ban", 0xED4245, "🔨"), "softban": ("Softban", 0xE74C3C, "🧹"),
    "unban": ("Unban", 0x57F287, "♻️"), "nickname": ("Nickname Change", 0x3498DB, "📝"),
    "clearwarns": ("Warnings Cleared", 0x57F287, "🧽"), "purge": ("Purge", 0x95A5A6, "🗑️"),
    "lock": ("Channel Locked", 0x95A5A6, "🔒"), "unlock": ("Channel Unlocked", 0x95A5A6, "🔓"),
    "slowmode": ("Slowmode", 0x95A5A6, "🐢"),
}
PAST = {"warn": "warned", "mute": "muted", "timeout": "timed out", "kick": "kicked", "ban": "banned",
        "softban": "softbanned", "unmute": "unmuted", "untimeout": "un-timed out", "unban": "unbanned",
        "nickname": "had their nickname changed", "clearwarns": "had their warnings cleared"}
PUNITIVE = {"warn", "mute", "timeout", "kick", "ban", "softban"}
MAX_TIMEOUT = dt.timedelta(days=28)


def case_embed(case: dict) -> discord.Embed:
    title, color, emoji = ACTION_META.get(case["action"], (case["action"].title(), utils.BRAND, "📌"))
    e = discord.Embed(title=f"{emoji} Case #{case['case_id']} • {title}", color=color, timestamp=utils.from_ts(case["created_at"]))
    if case["user_id"]:
        e.add_field(name="Target", value=f"<@{case['user_id']}> (`{case['user_id']}`)")
    e.add_field(name="Moderator", value=f"<@{case['moderator_id']}>")
    if case.get("expires_at"):
        e.add_field(name="Expires", value=discord.utils.format_dt(utils.from_ts(case["expires_at"]), "R"))
    e.add_field(name="Reason", value=utils.truncate(case.get("reason") or "No reason provided", 1000), inline=False)
    if case.get("extra"):
        e.add_field(name="Details", value=utils.truncate(case["extra"], 1000), inline=False)
    return e


class ModActions:
    def __init__(self, bot):
        self.bot = bot

    # ------------------------------------------------------------ plumbing
    async def record(self, guild, user_id: int, moderator_id: int, action: str, reason: str, *,
                     expires_at: Optional[float] = None, extra: Optional[str] = None) -> dict:
        res = await self.bot.db.execute(
            "INSERT INTO cases (guild_id, case_id, user_id, moderator_id, action, reason, created_at, expires_at, active, extra) "
            "VALUES (?, (SELECT COALESCE(MAX(case_id), 0) + 1 FROM cases WHERE guild_id = ?), ?, ?, ?, ?, ?, ?, 1, ?)",
            (guild.id, guild.id, user_id, moderator_id, action, reason, utils.now_ts(), expires_at, extra),
        )
        case = await self.bot.db.fetchone("SELECT * FROM cases WHERE id = ?", (res.lastrowid,))
        self.bot.dispatch("mod_case", guild, case)
        return case

    async def deactivate(self, guild_id: int, user_id: int, action: str) -> None:
        await self.bot.db.execute(
            "UPDATE cases SET active = 0 WHERE guild_id = ? AND user_id = ? AND action = ? AND active = 1",
            (guild_id, user_id, action))

    async def notify(self, guild, user, action: str, reason: str, expires_at: Optional[float] = None) -> None:
        if action not in PUNITIVE or not self.bot.settings.get(guild.id, "dm_on_action"):
            return
        title, color, emoji = ACTION_META[action]
        e = discord.Embed(title=f"{emoji} You were {PAST[action]} in {guild.name}", color=color, timestamp=utils.utcnow())
        e.add_field(name="Reason", value=utils.truncate(reason, 1000), inline=False)
        if expires_at:
            e.add_field(name="Expires", value=discord.utils.format_dt(utils.from_ts(expires_at), "R"))
        try:
            await user.send(embed=e)
        except (discord.Forbidden, discord.HTTPException):
            pass

    @staticmethod
    def audit_reason(moderator, reason: str) -> str:
        return utils.truncate(f"[{moderator}] {reason}", 500)

    def hierarchy_error(self, guild, moderator, target) -> Optional[str]:
        if not isinstance(target, discord.Member):
            return None
        if target.id == moderator.id:
            return "You can't do that to yourself."
        if target.id == guild.me.id:
            return "I can't do that to myself."
        if target.id == guild.owner_id:
            return "The server owner can't be moderated."
        if isinstance(moderator, discord.Member) and moderator.id != guild.owner_id and moderator.top_role <= target.top_role:
            return "You can't moderate someone whose highest role is equal to or above yours."
        if guild.me.top_role <= target.top_role:
            return "That member's highest role is equal to or above mine, so I can't moderate them. Move my role higher."
        return None

    # ------------------------------------------------------------- actions
    async def warn(self, guild, member, moderator, reason):
        case = await self.record(guild, member.id, moderator.id, "warn", reason)
        await self.notify(guild, member, "warn", reason)
        await self.check_thresholds(guild, member)
        return case

    async def kick(self, guild, member, moderator, reason):
        await self.notify(guild, member, "kick", reason)
        await member.kick(reason=self.audit_reason(moderator, reason))
        return await self.record(guild, member.id, moderator.id, "kick", reason)

    async def ban(self, guild, target, moderator, reason, delete_seconds: int = 0):
        if isinstance(target, discord.Member):
            await self.notify(guild, target, "ban", reason)
        await guild.ban(target, reason=self.audit_reason(moderator, reason), delete_message_seconds=delete_seconds)
        return await self.record(guild, target.id, moderator.id, "ban", reason)

    async def softban(self, guild, member, moderator, reason):
        await self.notify(guild, member, "softban", reason)
        audit = self.audit_reason(moderator, f"Softban: {reason}")
        await guild.ban(member, reason=audit, delete_message_seconds=86400)
        await guild.unban(member, reason=audit)
        return await self.record(guild, member.id, moderator.id, "softban", reason)

    async def unban(self, guild, user, moderator, reason):
        await guild.unban(user, reason=self.audit_reason(moderator, reason))
        return await self.record(guild, user.id, moderator.id, "unban", reason)

    async def timeout(self, guild, member, moderator, reason, duration: dt.timedelta):
        if duration > MAX_TIMEOUT:
            raise utils.UserFacingError("Discord timeouts can't be longer than 28 days. Use `mute` for longer punishments.")
        await member.timeout(duration, reason=self.audit_reason(moderator, reason))
        await self.deactivate(guild.id, member.id, "timeout")
        expires = utils.now_ts() + duration.total_seconds()
        await self.notify(guild, member, "timeout", reason, expires)
        return await self.record(guild, member.id, moderator.id, "timeout", reason, expires_at=expires)

    async def untimeout(self, guild, member, moderator, reason):
        await member.timeout(None, reason=self.audit_reason(moderator, reason))
        await self.deactivate(guild.id, member.id, "timeout")
        return await self.record(guild, member.id, moderator.id, "untimeout", reason)

    async def mute(self, guild, member, moderator, reason, duration: dt.timedelta):
        role = await self.get_muted_role(guild)
        if role >= guild.me.top_role:
            raise utils.UserFacingError("The Muted role is above my highest role, so I can't assign it. Move my role higher.")
        await member.add_roles(role, reason=self.audit_reason(moderator, reason))
        await self.deactivate(guild.id, member.id, "mute")
        expires = utils.now_ts() + duration.total_seconds()
        await self.notify(guild, member, "mute", reason, expires)
        return await self.record(guild, member.id, moderator.id, "mute", reason, expires_at=expires)

    async def unmute(self, guild, member, moderator, reason):
        role = await self.get_muted_role(guild, create=False)
        if role and role in member.roles:
            await member.remove_roles(role, reason=self.audit_reason(moderator, reason))
        await self.deactivate(guild.id, member.id, "mute")
        return await self.record(guild, member.id, moderator.id, "unmute", reason)

    async def nickname(self, guild, member, moderator, new_nick: Optional[str]):
        old = member.nick
        await member.edit(nick=new_nick, reason=self.audit_reason(moderator, "Nickname change"))
        return await self.record(guild, member.id, moderator.id, "nickname", f"{old or member.name} → {new_nick or 'reset'}")

    async def active_warn_count(self, guild_id: int, user_id: int) -> int:
        return await self.bot.db.fetchval(
            "SELECT COUNT(*) FROM cases WHERE guild_id = ? AND user_id = ? AND action = 'warn' AND active = 1",
            (guild_id, user_id), 0)

    # --------------------------------------------------------- muted role
    async def get_muted_role(self, guild, create: bool = True) -> Optional[discord.Role]:
        role_id = self.bot.settings.get(guild.id, "muted_role")
        role = guild.get_role(role_id) if role_id else None
        if role or not create:
            return role
        role = await guild.create_role(name="Muted", permissions=discord.Permissions.none(), reason="Muted role for the mute command")
        await self.bot.settings.set(guild.id, "muted_role", role.id)
        await self.apply_muted_overwrites(guild, role)
        return role

    async def apply_muted_overwrites(self, guild, role) -> None:
        text = discord.PermissionOverwrite(send_messages=False, add_reactions=False, send_messages_in_threads=False,
                                           create_public_threads=False, create_private_threads=False)
        voice = discord.PermissionOverwrite(speak=False, stream=False, send_messages=False, add_reactions=False)
        for channel in guild.channels:
            try:
                is_voice = isinstance(channel, (discord.VoiceChannel, discord.StageChannel))
                await channel.set_permissions(role, overwrite=voice if is_voice else text, reason="Apply Muted role")
            except (discord.Forbidden, discord.HTTPException):
                log.warning("Couldn't set Muted overwrites on #%s in %s", channel.name, guild.id)

    # ------------------------------------------------- automatic punishment
    async def apply_punishment(self, guild, member, action: str, duration: Optional[str], reason: str):
        """Used by automod and warning thresholds. The bot is the moderator. Never raises."""
        me = guild.me
        try:
            if self.hierarchy_error(guild, me, member) and action != "warn":
                log.info("Skipping %s on %s: hierarchy", action, member.id)
                return None
            if action == "warn":
                return await self.warn(guild, member, me, reason)
            td = utils.parse_duration(duration or self.bot.settings.get(guild.id, "default_timeout_duration"))
            if action == "timeout":
                return await self.timeout(guild, member, me, reason, min(td, MAX_TIMEOUT))
            if action == "mute":
                return await self.mute(guild, member, me, reason, td)
            if action == "kick":
                return await self.kick(guild, member, me, reason)
            if action == "ban":
                return await self.ban(guild, member, me, reason)
        except (discord.HTTPException, utils.UserFacingError, ValueError) as exc:
            log.warning("Automatic %s failed for %s in %s: %s", action, member.id, guild.id, exc)
        return None

    async def check_thresholds(self, guild, member) -> None:
        thresholds = self.bot.settings.get(guild.id, "warn_thresholds")
        count = await self.active_warn_count(guild.id, member.id)
        rule = thresholds.get(str(count))
        if rule:
            await self.apply_punishment(guild, member, rule["action"], rule.get("duration"), f"Automatic: reached {count} warnings")
