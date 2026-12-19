import asyncio
import logging
from typing import Optional

import discord
from discord.ext import commands

from core import utils
from core.checks import gate
from core.modactions import case_embed

log = logging.getLogger(__name__)

CATEGORIES = {
    "messages": "Message edits and deletions",
    "members": "Joins, leaves and nickname changes",
    "moderation": "Bans, kicks, timeouts and moderation cases",
    "roles": "Role creation, deletion, edits and member role changes",
    "channels": "Channel creation and deletion",
    "server": "Server setting and bot configuration changes",
}


class Logging(commands.Cog):
    category = "Logging"
    emoji = "📜"
    description = "Configurable audit-style logs sent to channels of your choice."

    def __init__(self, bot):
        self.bot = bot

    # ---------------------------------------------------------------- helpers
    def _channel(self, guild, category: str) -> Optional[discord.TextChannel]:
        s = self.bot.settings
        if category in s.get(guild.id, "log_disabled"):
            return None
        cid = s.get(guild.id, "log_channels").get(category)
        channel = guild.get_channel(cid) if cid else None
        if channel is None:
            return None
        perms = channel.permissions_for(guild.me)
        return channel if perms.send_messages and perms.embed_links else None

    async def send(self, guild, category: str, embed: discord.Embed, *, source_channel_id: Optional[int] = None) -> None:
        channel = self._channel(guild, category)
        if channel is None:
            return
        if source_channel_id and (source_channel_id in self.bot.settings.get(guild.id, "log_ignored_channels") or source_channel_id == channel.id):
            return
        embed.timestamp = embed.timestamp or utils.utcnow()
        try:
            await channel.send(embed=embed)
        except discord.HTTPException:
            log.warning("Failed to send %s log in guild %s", category, guild.id)

    async def _audit(self, guild, action, target_id: Optional[int] = None, within: float = 15):
        if not guild.me.guild_permissions.view_audit_log:
            return None
        try:
            async for entry in guild.audit_logs(limit=8, action=action):
                if target_id is not None and getattr(entry.target, "id", None) != target_id:
                    continue
                if (utils.utcnow() - entry.created_at).total_seconds() > within:
                    continue
                return entry
        except discord.HTTPException:
            pass
        return None

    def _by_bot(self, entry) -> bool:
        return entry is not None and entry.user is not None and entry.user.id == self.bot.user.id

    # --------------------------------------------------------------- commands
    @commands.group(name="logs", aliases=["logging"], invoke_without_command=True, usage="", help="Show the current logging configuration.", extras={"examples": ["!logs"]})
    @gate("mod_roles", "manage_guild")
    async def logs(self, ctx):
        s = self.bot.settings
        channels, disabled = s.get(ctx.guild.id, "log_channels"), s.get(ctx.guild.id, "log_disabled")
        e = discord.Embed(title="📜 Logging configuration", color=utils.BRAND)
        for cat, desc in CATEGORIES.items():
            cid = channels.get(cat)
            state = "🔴 Disabled" if cat in disabled else (f"🟢 <#{cid}>" if cid else "⚪ Not set")
            e.add_field(name=cat.title(), value=f"{desc}\n{state}", inline=False)
        ignored = s.get(ctx.guild.id, "log_ignored_channels")
        if ignored:
            e.add_field(name="Ignored channels", value=" ".join(f"<#{c}>" for c in ignored))
        p = ctx.clean_prefix
        e.set_footer(text=f"{p}logs set <category> [#channel] • {p}logs setall #channel • {p}logs disable/enable <category|all> • {p}logs ignore #channel")
        await ctx.send(embed=e)

    @logs.command(name="set", usage="<category> [channel]", help="Send a log category to a channel (defaults to this channel).", extras={"examples": ["!logs set moderation #mod-log"]})
    @gate("mod_roles", "manage_guild")
    async def logs_set(self, ctx, category: str, channel: Optional[discord.TextChannel] = None):
        category = category.lower()
        if category not in CATEGORIES:
            return await ctx.send(embed=utils.error(f"Unknown category. Choose from: {', '.join(f'`{c}`' for c in CATEGORIES)}"))
        channel = channel or ctx.channel
        await self._assign(ctx, [category], channel)

    @logs.command(name="setall", usage="[channel]", help="Send every log category to one channel.", extras={"examples": ["!logs setall #server-logs"]})
    @gate("mod_roles", "manage_guild")
    async def logs_setall(self, ctx, channel: Optional[discord.TextChannel] = None):
        await self._assign(ctx, list(CATEGORIES), channel or ctx.channel)

    async def _assign(self, ctx, cats, channel):
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.send_messages and perms.embed_links):
            return await ctx.send(embed=utils.error(f"I need **Send Messages** and **Embed Links** in {channel.mention}."))
        channels = self.bot.settings.get(ctx.guild.id, "log_channels")
        disabled = self.bot.settings.get(ctx.guild.id, "log_disabled")
        for c in cats:
            channels[c] = channel.id
            if c in disabled:
                disabled.remove(c)
        await self.bot.settings.set(ctx.guild.id, "log_channels", channels)
        await self.bot.settings.set(ctx.guild.id, "log_disabled", disabled)
        self.bot.dispatch("config_change", ctx.guild, ctx.author, f"Log categories **{', '.join(cats)}** now go to {channel.mention}")
        await ctx.send(embed=utils.success(f"Logging **{', '.join(cats)}** → {channel.mention}"))

    @logs.command(name="disable", usage="<category|all>", help="Turn a log category off.", extras={"examples": ["!logs disable messages"]})
    @gate("mod_roles", "manage_guild")
    async def logs_disable(self, ctx, category: str):
        await self._toggle(ctx, category.lower(), False)

    @logs.command(name="enable", usage="<category|all>", help="Turn a log category back on.", extras={"examples": ["!logs enable messages"]})
    @gate("mod_roles", "manage_guild")
    async def logs_enable(self, ctx, category: str):
        await self._toggle(ctx, category.lower(), True)

    async def _toggle(self, ctx, category: str, enable: bool):
        cats = list(CATEGORIES) if category == "all" else [category]
        if any(c not in CATEGORIES for c in cats):
            return await ctx.send(embed=utils.error(f"Unknown category. Choose from: {', '.join(f'`{c}`' for c in CATEGORIES)} or `all`."))
        disabled = set(self.bot.settings.get(ctx.guild.id, "log_disabled"))
        disabled = disabled - set(cats) if enable else disabled | set(cats)
        await self.bot.settings.set(ctx.guild.id, "log_disabled", sorted(disabled))
        await ctx.send(embed=utils.success(f"{'Enabled' if enable else 'Disabled'} logging for **{', '.join(cats)}**."))

    @logs.command(name="ignore", usage="<channel>", help="Toggle ignoring message logs from a channel.", extras={"examples": ["!logs ignore #staff-chat"]})
    @gate("mod_roles", "manage_guild")
    async def logs_ignore(self, ctx, channel: discord.TextChannel):
        added = await self.bot.settings.toggle_in_list(ctx.guild.id, "log_ignored_channels", channel.id)
        await ctx.send(embed=utils.success(f"{channel.mention} is {'now ignored' if added else 'no longer ignored'} by message logs."))

    # ---------------------------------------------------------------- events
    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload):
        if not payload.guild_id:
            return
        guild = self.bot.get_guild(payload.guild_id)
        if guild is None:
            return
        msg = payload.cached_message
        if msg is not None and msg.author.bot:
            return
        e = discord.Embed(title="🗑️ Message deleted", color=utils.ERROR)
        e.add_field(name="Channel", value=f"<#{payload.channel_id}>")
        if msg is not None:
            e.set_author(name=str(msg.author), icon_url=msg.author.display_avatar.url)
            e.add_field(name="Author", value=f"{msg.author.mention} (`{msg.author.id}`)")
            e.description = utils.truncate(msg.content or "*No text content*", 3500)
            if msg.attachments:
                e.add_field(name="Attachments", value=utils.truncate("\n".join(a.filename for a in msg.attachments), 1000), inline=False)
        else:
            e.description = "*Content unavailable (message wasn't cached).*"
        e.set_footer(text=f"Message ID: {payload.message_id}")
        await self.send(guild, "messages", e, source_channel_id=payload.channel_id)

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, payload):
        guild = self.bot.get_guild(payload.guild_id) if payload.guild_id else None
        if guild is None:
            return
        e = discord.Embed(title="🗑️ Bulk delete", description=f"**{len(payload.message_ids)}** messages deleted in <#{payload.channel_id}>.", color=utils.ERROR)
        await self.send(guild, "messages", e, source_channel_id=payload.channel_id)

    @commands.Cog.listener()
    async def on_message_edit(self, before, after):
        if not after.guild or after.author.bot or before.content == after.content:
            return
        e = discord.Embed(title="✏️ Message edited", color=utils.WARNING, url=after.jump_url)
        e.set_author(name=str(after.author), icon_url=after.author.display_avatar.url)
        e.add_field(name="Before", value=utils.truncate(before.content or "*empty*", 1000), inline=False)
        e.add_field(name="After", value=utils.truncate(after.content or "*empty*", 1000), inline=False)
        e.add_field(name="Channel", value=after.channel.mention)
        e.add_field(name="Author", value=f"{after.author.mention} (`{after.author.id}`)")
        await self.send(after.guild, "messages", e, source_channel_id=after.channel.id)

    @commands.Cog.listener()
    async def on_member_join(self, member):
        e = discord.Embed(title="📥 Member joined", description=f"{member.mention} (`{member.id}`)", color=utils.SUCCESS)
        e.set_thumbnail(url=member.display_avatar.url)
        e.add_field(name="Account created", value=discord.utils.format_dt(member.created_at, "R"))
        e.add_field(name="Member count", value=str(member.guild.member_count))
        if (utils.utcnow() - member.created_at).days < 7:
            e.add_field(name="⚠️ New account", value="Created less than 7 days ago.", inline=False)
        await self.send(member.guild, "members", e)

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        e = discord.Embed(title="📤 Member left", description=f"{member.mention} (`{member.id}`)", color=utils.ERROR)
        e.set_thumbnail(url=member.display_avatar.url)
        roles = [r.mention for r in member.roles if r != member.guild.default_role]
        if roles:
            e.add_field(name="Roles", value=utils.truncate(" ".join(roles), 1000), inline=False)
        if member.joined_at:
            e.add_field(name="Joined", value=discord.utils.format_dt(member.joined_at, "R"))
        await self.send(member.guild, "members", e)
        await asyncio.sleep(2)  # give the audit log time to update
        entry = await self._audit(member.guild, discord.AuditLogAction.kick, member.id, within=10)
        if entry and not self._by_bot(entry):
            k = discord.Embed(title="👢 Member kicked", color=0xE74C3C)
            k.add_field(name="Member", value=f"{member} (`{member.id}`)")
            k.add_field(name="Moderator", value=entry.user.mention if entry.user else "Unknown")
            k.add_field(name="Reason", value=entry.reason or "No reason provided", inline=False)
            await self.send(member.guild, "moderation", k)

    @commands.Cog.listener()
    async def on_member_ban(self, guild, user):
        await asyncio.sleep(1)
        entry = await self._audit(guild, discord.AuditLogAction.ban, user.id)
        if self._by_bot(entry):
            return  # already covered by the moderation case log
        e = discord.Embed(title="🔨 Member banned", color=utils.ERROR)
        e.add_field(name="User", value=f"{user} (`{user.id}`)")
        e.add_field(name="Moderator", value=entry.user.mention if entry and entry.user else "Unknown")
        e.add_field(name="Reason", value=(entry.reason if entry else None) or "No reason provided", inline=False)
        await self.send(guild, "moderation", e)

    @commands.Cog.listener()
    async def on_member_unban(self, guild, user):
        await asyncio.sleep(1)
        entry = await self._audit(guild, discord.AuditLogAction.unban, user.id)
        if self._by_bot(entry):
            return
        e = discord.Embed(title="♻️ Member unbanned", color=utils.SUCCESS)
        e.add_field(name="User", value=f"{user} (`{user.id}`)")
        e.add_field(name="Moderator", value=entry.user.mention if entry and entry.user else "Unknown")
        await self.send(guild, "moderation", e)

    @commands.Cog.listener()
    async def on_member_update(self, before, after):
        guild = after.guild
        if before.nick != after.nick:
            e = discord.Embed(title="📝 Nickname changed", color=utils.INFO)
            e.set_author(name=str(after), icon_url=after.display_avatar.url)
            e.add_field(name="Before", value=before.nick or "*none*")
            e.add_field(name="After", value=after.nick or "*none*")
            e.add_field(name="Member", value=after.mention)
            await self.send(guild, "members", e)
        if before.roles != after.roles:
            added = [r for r in after.roles if r not in before.roles]
            removed = [r for r in before.roles if r not in after.roles]
            if added or removed:
                entry = await self._audit(guild, discord.AuditLogAction.member_role_update, after.id, within=10)
                if True:
                    e = discord.Embed(title="🏷️ Member roles updated", color=utils.INFO)
                    e.set_author(name=str(after), icon_url=after.display_avatar.url)
                    e.add_field(name="Member", value=after.mention)
                    if entry and entry.user:
                        e.add_field(name="Changed by", value=entry.user.mention)
                    if added:
                        e.add_field(name="Added", value=" ".join(r.mention for r in added), inline=False)
                    if removed:
                        e.add_field(name="Removed", value=" ".join(r.mention for r in removed), inline=False)
                    await self.send(guild, "roles", e)
        if before.timed_out_until != after.timed_out_until and after.timed_out_until:
            entry = await self._audit(guild, discord.AuditLogAction.member_update, after.id, within=10)
            if not self._by_bot(entry):
                e = discord.Embed(title="⏳ Member timed out", color=0xE67E22)
                e.add_field(name="Member", value=after.mention)
                e.add_field(name="Until", value=discord.utils.format_dt(after.timed_out_until, "f"))
                if entry and entry.user:
                    e.add_field(name="Moderator", value=entry.user.mention)
                if entry and entry.reason:
                    e.add_field(name="Reason", value=entry.reason, inline=False)
                await self.send(guild, "moderation", e)

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel):
        entry = await self._audit(channel.guild, discord.AuditLogAction.channel_create, channel.id)
        e = discord.Embed(title="➕ Channel created", description=f"{channel.mention} (`{channel.name}`)", color=utils.SUCCESS)
        e.add_field(name="Type", value=str(channel.type).replace("_", " ").title())
        if entry and entry.user:
            e.add_field(name="Created by", value=entry.user.mention)
        await self.send(channel.guild, "channels", e)

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):
        entry = await self._audit(channel.guild, discord.AuditLogAction.channel_delete, channel.id)
        e = discord.Embed(title="➖ Channel deleted", description=f"`#{channel.name}`", color=utils.ERROR)
        e.add_field(name="Type", value=str(channel.type).replace("_", " ").title())
        if entry and entry.user:
            e.add_field(name="Deleted by", value=entry.user.mention)
        await self.send(channel.guild, "channels", e)

    @commands.Cog.listener()
    async def on_guild_role_create(self, role):
        await self.send(role.guild, "roles", discord.Embed(title="➕ Role created", description=f"{role.mention} (`{role.name}`)", color=utils.SUCCESS))

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role):
        await self.send(role.guild, "roles", discord.Embed(title="➖ Role deleted", description=f"`{role.name}`", color=utils.ERROR))

    @commands.Cog.listener()
    async def on_guild_role_update(self, before, after):
        changes = []
        if before.name != after.name:
            changes.append(f"**Name:** `{before.name}` → `{after.name}`")
        if before.color != after.color:
            changes.append(f"**Color:** `{before.color}` → `{after.color}`")
        if before.permissions != after.permissions:
            diff = [p for (p, v) in after.permissions if getattr(before.permissions, p) != v]
            changes.append("**Permissions changed:** " + ", ".join(f"`{p}` {'✅' if getattr(after.permissions, p) else '❌'}" for p in diff[:15]))
        if before.hoist != after.hoist:
            changes.append(f"**Hoisted:** {before.hoist} → {after.hoist}")
        if before.mentionable != after.mentionable:
            changes.append(f"**Mentionable:** {before.mentionable} → {after.mentionable}")
        if changes:
            await self.send(after.guild, "roles", discord.Embed(title="🛠️ Role updated", description=f"{after.mention}\n" + "\n".join(changes), color=utils.WARNING))

    @commands.Cog.listener()
    async def on_guild_update(self, before, after):
        changes = []
        for attr, label in (("name", "Name"), ("verification_level", "Verification level"), ("afk_timeout", "AFK timeout"),
                            ("system_channel", "System channel"), ("owner_id", "Owner"), ("explicit_content_filter", "Content filter")):
            if getattr(before, attr) != getattr(after, attr):
                changes.append(f"**{label}:** `{getattr(before, attr)}` → `{getattr(after, attr)}`")
        if before.icon != after.icon:
            changes.append("**Icon** was changed")
        if changes:
            await self.send(after, "server", discord.Embed(title="⚙️ Server updated", description="\n".join(changes), color=utils.WARNING))

    @commands.Cog.listener()
    async def on_mod_case(self, guild, case):
        await self.send(guild, "moderation", case_embed(case))

    @commands.Cog.listener()
    async def on_config_change(self, guild, user, text):
        e = discord.Embed(title="⚙️ Bot configuration changed", description=text, color=utils.INFO)
        e.add_field(name="By", value=f"{user.mention} (`{user.id}`)")
        await self.send(guild, "server", e)


async def setup(bot):
    await bot.add_cog(Logging(bot))
