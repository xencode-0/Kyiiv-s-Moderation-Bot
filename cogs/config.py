import logging
from typing import Optional

import discord
from discord.ext import commands

from core import ui, utils
from core.checks import gate

log = logging.getLogger(__name__)
ROLE_SETTINGS = {
    "modroles": ("mod_roles", "Moderation staff roles (can use moderation commands without the Discord permission)"),
    "embedroles": ("embed_roles", "Roles allowed to use the embed builder, announce and say"),
    "giveawayroles": ("giveaway_roles", "Roles allowed to manage giveaways"),
}
THRESHOLD_ACTIONS = ("timeout", "mute", "kick", "ban")


class SetupView(ui.OwnedView):
    """Interactive first-time setup using native channel/role pickers."""

    def __init__(self, ctx):
        super().__init__(ctx.author.id, timeout=300)
        self.bot = ctx.bot
        self.notes = []

    async def _say(self, interaction, text):
        self.notes.append(text)
        e = interaction.message.embeds[0]
        e.description = e.description.split("\n\n**Changes**")[0] + "\n\n**Changes**\n" + "\n".join(f"• {n}" for n in self.notes[-8:])
        await interaction.response.edit_message(embed=e, view=self)

    @discord.ui.select(cls=discord.ui.ChannelSelect, channel_types=[discord.ChannelType.text], placeholder="📜 Log channel (all categories)", row=0)
    async def log_channel(self, interaction, select):
        channel = interaction.guild.get_channel(select.values[0].id)
        perms = channel.permissions_for(interaction.guild.me)
        if not (perms.send_messages and perms.embed_links):
            return await interaction.response.send_message(embed=utils.error(f"I need Send Messages and Embed Links in {channel.mention}."), ephemeral=True)
        s = self.bot.settings
        await s.set(interaction.guild_id, "log_channels", {c: channel.id for c in ("messages", "members", "moderation", "roles", "channels", "server")})
        await s.set(interaction.guild_id, "log_disabled", [])
        await self._say(interaction, f"All log categories → {channel.mention}")

    @discord.ui.select(cls=discord.ui.ChannelSelect, channel_types=[discord.ChannelType.text], placeholder="👋 Welcome channel", row=1)
    async def welcome_channel(self, interaction, select):
        channel = interaction.guild.get_channel(select.values[0].id)
        if not channel.permissions_for(interaction.guild.me).send_messages:
            return await interaction.response.send_message(embed=utils.error(f"I can't send messages in {channel.mention}."), ephemeral=True)
        await self.bot.settings.set(interaction.guild_id, "welcome_channel", channel.id)
        await self.bot.settings.set(interaction.guild_id, "welcome_enabled", True)
        await self._say(interaction, f"Welcome messages enabled in {channel.mention}")

    @discord.ui.select(cls=discord.ui.ChannelSelect, channel_types=[discord.ChannelType.text], placeholder="💡 Suggestions channel", row=2)
    async def suggestion_channel(self, interaction, select):
        channel = interaction.guild.get_channel(select.values[0].id)
        if not channel.permissions_for(interaction.guild.me).send_messages:
            return await interaction.response.send_message(embed=utils.error(f"I can't send messages in {channel.mention}."), ephemeral=True)
        await self.bot.settings.set(interaction.guild_id, "suggestion_channel", channel.id)
        await self._say(interaction, f"Suggestions → {channel.mention}")

    @discord.ui.select(cls=discord.ui.RoleSelect, placeholder="🛡️ Moderator roles", min_values=0, max_values=10, row=3)
    async def mod_roles(self, interaction, select):
        ids = [r.id for r in select.values if not r.is_default()]
        await self.bot.settings.set(interaction.guild_id, "mod_roles", ids)
        await self._say(interaction, "Moderator roles: " + (" ".join(f"<@&{i}>" for i in ids) or "none"))

    @discord.ui.button(label="Done", style=discord.ButtonStyle.success, row=4)
    async def done(self, interaction, button):
        for child in self.children:
            child.disabled = True
        self.stop()
        await interaction.response.edit_message(view=self)

    @discord.ui.button(label="Turn on automod", style=discord.ButtonStyle.secondary, row=4)
    async def automod(self, interaction, button):
        await self.bot.settings.set(interaction.guild_id, "automod_enabled", True)
        await self._say(interaction, "Auto moderation enabled (see `automod`)")

    @discord.ui.button(label="Turn on leveling", style=discord.ButtonStyle.secondary, row=4)
    async def leveling(self, interaction, button):
        await self.bot.settings.set(interaction.guild_id, "xp_enabled", True)
        await self._say(interaction, "Leveling enabled (see `levelconfig`)")


class Configuration(commands.Cog):
    category = "Configuration"
    emoji = "⚙️"
    description = "Central server configuration and the setup wizard."

    def __init__(self, bot):
        self.bot = bot

    def _announce(self, ctx, text):
        self.bot.dispatch("config_change", ctx.guild, ctx.author, text)

    @commands.command(help="Interactive first-time setup: pick log, welcome and suggestion channels and moderator roles.", extras={"examples": ["!setup"]})
    @commands.has_permissions(manage_guild=True)
    async def setup(self, ctx):
        view = SetupView(ctx)
        e = discord.Embed(title="🧰 Server setup", description="Pick channels and roles below. Each choice is saved immediately. Fine-tune later with `config`, `logs`, `welcome`, `automod` and `levelconfig`.\n\n**Changes**\n• none yet", color=utils.BRAND)
        view.message = await ctx.send(embed=e, view=view)

    @commands.group(name="config", aliases=["settings"], invoke_without_command=True, usage="", help="View and change this server's configuration.", extras={"examples": ["!config", "!config prefix ?"]})
    @commands.has_permissions(manage_guild=True)
    async def config(self, ctx):
        s, gid = self.bot.settings, ctx.guild.id
        roles = lambda key: " ".join(f"<@&{r}>" for r in s.get(gid, key)) or "none"
        logs = s.get(gid, "log_channels")
        sc = s.get(gid, "suggestion_channel")
        e = discord.Embed(title=f"⚙️ {ctx.guild.name} configuration", color=utils.BRAND)
        e.add_field(name="Prefix", value=f"`{s.get(gid, 'prefix')}`")
        e.add_field(name="Confirmations", value="on" if s.get(gid, "confirm_actions") else "off")
        e.add_field(name="DM on punishment", value="on" if s.get(gid, "dm_on_action") else "off")
        e.add_field(name="Default durations", value=f"mute `{s.get(gid, 'default_mute_duration')}` • timeout `{s.get(gid, 'default_timeout_duration')}`")
        e.add_field(name="Muted role", value=f"<@&{s.get(gid, 'muted_role')}>" if s.get(gid, "muted_role") else "auto-created")
        e.add_field(name="Suggestions", value=f"<#{sc}>" if sc else "not set")
        e.add_field(name="Moderator roles", value=roles("mod_roles"), inline=False)
        e.add_field(name="Embed/announce roles", value=roles("embed_roles"))
        e.add_field(name="Giveaway roles", value=roles("giveaway_roles"))
        thresholds = s.get(gid, "warn_thresholds")
        e.add_field(name="Warning actions", value="\n".join(f"{n} warnings → {v['action']}" + (f" ({v['duration']})" if v.get("duration") else "") for n, v in sorted(thresholds.items(), key=lambda x: int(x[0]))) or "none", inline=False)
        e.add_field(name="Systems", value=f"Logging: {len(logs)} categories set • AutoMod: {'on' if s.get(gid, 'automod_enabled') else 'off'} • Leveling: {'on' if s.get(gid, 'xp_enabled') else 'off'} • Welcome: {'on' if s.get(gid, 'welcome_enabled') else 'off'}", inline=False)
        p = ctx.clean_prefix
        e.set_footer(text=f"{p}config prefix/modroles/embedroles/giveawayroles/suggestions/muterole/duration/warnaction/confirm/dm/reset • {p}setup for the wizard")
        await ctx.send(embed=e)

    @config.command(name="prefix", usage="<new prefix>", help="Change the command prefix for this server.", extras={"examples": ["!config prefix ?"]})
    @commands.has_permissions(manage_guild=True)
    async def cfg_prefix(self, ctx, prefix: str):
        if not 1 <= len(prefix) <= 5 or any(c.isspace() for c in prefix) or prefix in ("@", "<"):
            return await ctx.send(embed=utils.error("Prefixes must be 1-5 characters with no spaces."))
        await self.bot.settings.set(ctx.guild.id, "prefix", prefix)
        self._announce(ctx, f"Prefix changed to `{prefix}`")
        await ctx.send(embed=utils.success(f"Prefix is now `{prefix}`. You can always use {self.bot.user.mention} as a prefix too."))

    async def _roles_cmd(self, ctx, name: str, action: Optional[str], role: Optional[discord.Role]):
        key, desc = ROLE_SETTINGS[name]
        action = (action or "list").lower()
        current = self.bot.settings.get(ctx.guild.id, key)
        if action == "list":
            return await ctx.send(embed=discord.Embed(title=desc, description=" ".join(f"<@&{r}>" for r in current) or "No roles set. Members need the matching Discord permission.", color=utils.BRAND))
        if action not in ("add", "remove") or role is None:
            return await ctx.send(embed=utils.error(f"Usage: `{ctx.clean_prefix}config {name} <add|remove|list> [role]`"))
        if action == "add" and role.id not in current:
            if len(current) >= 20:
                return await ctx.send(embed=utils.error("At most 20 roles."))
            current.append(role.id)
        elif action == "remove" and role.id in current:
            current.remove(role.id)
        await self.bot.settings.set(ctx.guild.id, key, current)
        self._announce(ctx, f"`{name}` {action}: {role.mention}")
        await ctx.send(embed=utils.success(f"{role.mention} {'added to' if action == 'add' else 'removed from'} **{name}**."))

    @config.command(name="modroles", usage="<add|remove|list> [role]", help="Roles that may use moderation commands (in addition to Discord permissions).", extras={"examples": ["!config modroles add @Moderator"]})
    @commands.has_permissions(manage_guild=True)
    async def cfg_modroles(self, ctx, action: Optional[str] = None, role: Optional[discord.Role] = None):
        await self._roles_cmd(ctx, "modroles", action, role)

    @config.command(name="embedroles", usage="<add|remove|list> [role]", help="Roles allowed to use the embed builder, announce and say.")
    @commands.has_permissions(manage_guild=True)
    async def cfg_embedroles(self, ctx, action: Optional[str] = None, role: Optional[discord.Role] = None):
        await self._roles_cmd(ctx, "embedroles", action, role)

    @config.command(name="giveawayroles", usage="<add|remove|list> [role]", help="Roles allowed to manage giveaways.")
    @commands.has_permissions(manage_guild=True)
    async def cfg_giveawayroles(self, ctx, action: Optional[str] = None, role: Optional[discord.Role] = None):
        await self._roles_cmd(ctx, "giveawayroles", action, role)

    @config.command(name="suggestions", usage="<channel|off>", help="Set the channel where suggestions are posted.", extras={"examples": ["!config suggestions #suggestions"]})
    @commands.has_permissions(manage_guild=True)
    async def cfg_suggestions(self, ctx, channel: Optional[discord.TextChannel] = None):
        if channel is None:
            if ctx.message.content.lower().endswith("off"):
                await self.bot.settings.set(ctx.guild.id, "suggestion_channel", None)
                return await ctx.send(embed=utils.success("Suggestions disabled."))
            return await ctx.send(embed=utils.command_usage_embed(ctx, ctx.command))
        if not channel.permissions_for(ctx.guild.me).send_messages:
            return await ctx.send(embed=utils.error(f"I can't send messages in {channel.mention}."))
        await self.bot.settings.set(ctx.guild.id, "suggestion_channel", channel.id)
        self._announce(ctx, f"Suggestion channel set to {channel.mention}")
        await ctx.send(embed=utils.success(f"Suggestions will be posted in {channel.mention}."))

    @config.command(name="muterole", usage="<role|reset>", help="Use an existing role for mutes (reset = auto-create a Muted role).")
    @commands.has_permissions(manage_guild=True)
    async def cfg_muterole(self, ctx, role: Optional[discord.Role] = None):
        if role is None:
            await self.bot.settings.set(ctx.guild.id, "muted_role", None)
            return await ctx.send(embed=utils.success("Mute role reset. I'll create a `Muted` role when needed."))
        if role.is_default() or role.managed:
            return await ctx.send(embed=utils.error("Choose a normal role."))
        await self.bot.settings.set(ctx.guild.id, "muted_role", role.id)
        await ctx.send(embed=utils.success(f"Mutes will use {role.mention}. Make sure it denies Send Messages/Speak in your channels."))

    @config.command(name="duration", usage="<mute|timeout> <duration>", help="Set the default mute or timeout duration.", extras={"examples": ["!config duration mute 2h"]})
    @commands.has_permissions(manage_guild=True)
    async def cfg_duration(self, ctx, kind: str, duration: utils.Duration):
        kind = kind.lower()
        if kind not in ("mute", "timeout"):
            return await ctx.send(embed=utils.error("Choose `mute` or `timeout`."))
        if kind == "timeout" and duration.total_seconds() > 28 * 86400:
            return await ctx.send(embed=utils.error("Timeouts can't exceed 28 days."))
        text = utils.format_duration(duration.total_seconds()).replace(" ", "")
        await self.bot.settings.set(ctx.guild.id, f"default_{kind}_duration", text)
        await ctx.send(embed=utils.success(f"Default {kind} duration is now **{text}**."))

    @config.command(name="warnaction", usage="<warning count> <action|off> [duration]", help=f"Automatically punish members who reach N active warnings. Actions: {', '.join(THRESHOLD_ACTIONS)}.", extras={"examples": ["!config warnaction 3 timeout 1h", "!config warnaction 5 kick", "!config warnaction 3 off"]})
    @commands.has_permissions(manage_guild=True)
    async def cfg_warnaction(self, ctx, count: int, action: str, duration: Optional[utils.Duration] = None):
        if not 1 <= count <= 50:
            return await ctx.send(embed=utils.error("Warning count must be 1-50."))
        thresholds = self.bot.settings.get(ctx.guild.id, "warn_thresholds")
        action = action.lower()
        if action == "off":
            thresholds.pop(str(count), None)
            msg = f"Removed the action for {count} warnings."
        elif action in THRESHOLD_ACTIONS:
            if action == "timeout" and duration and duration.total_seconds() > 28 * 86400:
                return await ctx.send(embed=utils.error("Timeouts can't exceed 28 days."))
            entry = {"action": action}
            if action in ("timeout", "mute"):
                entry["duration"] = utils.format_duration((duration or utils.parse_duration("1h")).total_seconds()).replace(" ", "")
            thresholds[str(count)] = entry
            msg = f"At **{count}** warnings members will get: **{action}**" + (f" ({entry['duration']})" if "duration" in entry else "") + "."
        else:
            return await ctx.send(embed=utils.error(f"Action must be one of: {', '.join(THRESHOLD_ACTIONS)}, or `off`."))
        await self.bot.settings.set(ctx.guild.id, "warn_thresholds", thresholds)
        self._announce(ctx, msg)
        await ctx.send(embed=utils.success(msg))

    @config.command(name="confirm", usage="<on|off>", help="Require confirmation for destructive moderation commands.")
    @commands.has_permissions(manage_guild=True)
    async def cfg_confirm(self, ctx, state: bool):
        await self.bot.settings.set(ctx.guild.id, "confirm_actions", state)
        await ctx.send(embed=utils.success(f"Confirmation prompts are **{'on' if state else 'off'}**."))

    @config.command(name="dm", usage="<on|off>", help="DM members when they are warned, muted, kicked or banned.")
    @commands.has_permissions(manage_guild=True)
    async def cfg_dm(self, ctx, state: bool):
        await self.bot.settings.set(ctx.guild.id, "dm_on_action", state)
        await ctx.send(embed=utils.success(f"Punishment DMs are **{'on' if state else 'off'}**."))

    @config.command(name="reset", help="Reset ALL bot settings for this server (moderation history and data are kept).")
    @commands.has_permissions(administrator=True)
    async def cfg_reset(self, ctx):
        if not await ui.confirm(ctx, "Reset **all** settings for this server to their defaults?"):
            return
        await self.bot.settings.reset_guild(ctx.guild.id)
        await ctx.send(embed=utils.success("All settings were reset to defaults."))


async def setup(bot):
    await bot.add_cog(Configuration(bot))
