import logging
from typing import Optional

import discord
from discord.ext import commands

from core import ui, utils
from core.checks import gate

log = logging.getLogger(__name__)
VARIABLES = "`{user}` mention • `{username}` name • `{displayname}` display name • `{userid}` ID • `{server}` server name • `{membercount}` member count"


class WelcomeSetupView(ui.OwnedView):
    def __init__(self, cog, author_id):
        super().__init__(author_id, timeout=300)
        self.cog = cog

    async def _edit(self, interaction, title, key, current):
        async def cb(inter, v):
            await self.cog.bot.settings.set(inter.guild_id, key, v["text"])
            await inter.response.send_message(embed=utils.success("Saved! Use `welcome test` to preview it."), ephemeral=True)
        specs = [{"key": "text", "label": "Message", "style": discord.TextStyle.paragraph, "max_length": 1000, "default": current, "placeholder": "Variables: {user} {server} {membercount}"}]
        await interaction.response.send_modal(ui.FieldsModal(title, specs, cb))

    @discord.ui.button(label="Edit welcome message", style=discord.ButtonStyle.primary, row=0)
    async def edit_welcome(self, interaction, button):
        await self._edit(interaction, "Welcome message", "welcome_message", self.cog.bot.settings.get(interaction.guild_id, "welcome_message"))

    @discord.ui.button(label="Edit goodbye message", style=discord.ButtonStyle.primary, row=0)
    async def edit_goodbye(self, interaction, button):
        await self._edit(interaction, "Goodbye message", "goodbye_message", self.cog.bot.settings.get(interaction.guild_id, "goodbye_message"))

    @discord.ui.button(label="Edit embed title/color", style=discord.ButtonStyle.secondary, row=0)
    async def edit_style(self, interaction, button):
        s = self.cog.bot.settings
        async def cb(inter, v):
            try:
                color = utils.parse_color(v["color"]) if v["color"] else s.get(inter.guild_id, "welcome_color")
            except ValueError as exc:
                return await inter.response.send_message(embed=utils.error(str(exc)), ephemeral=True)
            await s.set(inter.guild_id, "welcome_title", v["title"])
            await s.set(inter.guild_id, "welcome_color", color)
            await inter.response.send_message(embed=utils.success("Saved!"), ephemeral=True)
        specs = [{"key": "title", "label": "Embed title", "required": False, "max_length": 200, "default": s.get(interaction.guild_id, "welcome_title")},
                 {"key": "color", "label": "Embed color", "required": False, "max_length": 20, "default": f"#{s.get(interaction.guild_id, 'welcome_color'):06x}"}]
        await interaction.response.send_modal(ui.FieldsModal("Welcome embed style", specs, cb))

    @discord.ui.button(label="Toggle welcome", style=discord.ButtonStyle.success, row=1)
    async def toggle_welcome(self, interaction, button):
        s = self.cog.bot.settings
        new = not s.get(interaction.guild_id, "welcome_enabled")
        await s.set(interaction.guild_id, "welcome_enabled", new)
        await interaction.response.send_message(embed=utils.success(f"Welcome messages **{'enabled' if new else 'disabled'}**."), ephemeral=True)

    @discord.ui.button(label="Toggle goodbye", style=discord.ButtonStyle.success, row=1)
    async def toggle_goodbye(self, interaction, button):
        s = self.cog.bot.settings
        new = not s.get(interaction.guild_id, "goodbye_enabled")
        if new and not s.get(interaction.guild_id, "goodbye_channel"):
            await s.set(interaction.guild_id, "goodbye_channel", s.get(interaction.guild_id, "welcome_channel"))
        await s.set(interaction.guild_id, "goodbye_enabled", new)
        await interaction.response.send_message(embed=utils.success(f"Goodbye messages **{'enabled' if new else 'disabled'}**."), ephemeral=True)


class Welcome(commands.Cog):
    category = "Welcome"
    emoji = "👋"
    description = "Welcome and goodbye messages plus automatic roles."

    def __init__(self, bot):
        self.bot = bot

    # ----------------------------------------------------------------- helpers
    async def send_message(self, member: discord.Member, kind: str) -> bool:
        s, g = self.bot.settings, member.guild
        cid = s.get(g.id, f"{kind}_channel")
        channel = g.get_channel(cid) if cid else None
        if channel is None:
            return False
        perms = channel.permissions_for(g.me)
        if not perms.send_messages:
            return False
        text = utils.render_template(s.get(g.id, f"{kind}_message"), member, g)
        try:
            if kind == "welcome" and s.get(g.id, "welcome_embed") and perms.embed_links:
                e = discord.Embed(title=utils.render_template(s.get(g.id, "welcome_title"), member, g) or None, description=text, color=s.get(g.id, "welcome_color"), timestamp=utils.utcnow())
                e.set_thumbnail(url=member.display_avatar.url)
                e.set_footer(text=f"Member #{g.member_count}")
                await channel.send(content=member.mention, embed=e, allowed_mentions=discord.AllowedMentions(users=[member]))
            elif kind == "goodbye" and perms.embed_links:
                e = discord.Embed(description=text, color=utils.ERROR, timestamp=utils.utcnow())
                e.set_thumbnail(url=member.display_avatar.url)
                await channel.send(embed=e)
            else:
                await channel.send(text, allowed_mentions=discord.AllowedMentions(users=[member]))
            return True
        except discord.HTTPException:
            log.warning("Couldn't send %s message in guild %s", kind, g.id)
            return False

    async def give_autoroles(self, member: discord.Member):
        rows = await self.bot.db.fetchall("SELECT role_id FROM autoroles WHERE guild_id = ?", (member.guild.id,))
        roles = []
        for r in rows:
            role = member.guild.get_role(r["role_id"])
            if role and not role.managed and role < member.guild.me.top_role and role not in member.roles:
                roles.append(role)
        if roles:
            try:
                await member.add_roles(*roles, reason="Automatic roles")
            except discord.HTTPException:
                log.warning("Couldn't assign autoroles in guild %s", member.guild.id)

    # --------------------------------------------------------------- listeners
    @commands.Cog.listener()
    async def on_member_join(self, member):
        if self.bot.settings.get(member.guild.id, "welcome_enabled"):
            await self.send_message(member, "welcome")
        if not member.pending:
            await self.give_autoroles(member)

    @commands.Cog.listener()
    async def on_member_update(self, before, after):
        if before.pending and not after.pending:  # passed membership screening
            await self.give_autoroles(after)

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        if self.bot.settings.get(member.guild.id, "goodbye_enabled"):
            await self.send_message(member, "goodbye")

    # ---------------------------------------------------------------- commands
    @commands.group(name="welcome", invoke_without_command=True, usage="", help="Configure welcome and goodbye messages.", extras={"examples": ["!welcome setup #welcome"]})
    @gate("mod_roles", "manage_guild")
    async def welcome(self, ctx):
        await self.welcome_status(ctx)

    @welcome.command(name="setup", usage="[channel]", help="Set the welcome channel, enable welcome messages and open the customization panel.", extras={"examples": ["!welcome setup #welcome"]})
    @gate("mod_roles", "manage_guild")
    async def welcome_setup(self, ctx, channel: Optional[discord.TextChannel] = None):
        channel = channel or ctx.channel
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.send_messages and perms.embed_links):
            return await ctx.send(embed=utils.error(f"I need Send Messages and Embed Links in {channel.mention}."))
        await self.bot.settings.set(ctx.guild.id, "welcome_channel", channel.id)
        await self.bot.settings.set(ctx.guild.id, "welcome_enabled", True)
        self.bot.dispatch("config_change", ctx.guild, ctx.author, f"Welcome messages enabled in {channel.mention}")
        view = WelcomeSetupView(self, ctx.author.id)
        e = discord.Embed(title="👋 Welcome setup", description=f"Welcome messages are **on** in {channel.mention}.\nCustomize them with the buttons, then run `{ctx.clean_prefix}welcome test`.\n\n**Variables:** {VARIABLES}", color=utils.BRAND)
        view.message = await ctx.send(embed=e, view=view)

    @welcome.command(name="status", help="Show the current welcome configuration.")
    @gate("mod_roles", "manage_guild")
    async def welcome_status(self, ctx):
        s, gid = self.bot.settings, ctx.guild.id
        e = discord.Embed(title="👋 Welcome configuration", color=utils.BRAND)
        wc, gc = s.get(gid, "welcome_channel"), s.get(gid, "goodbye_channel")
        e.add_field(name=f"Welcome — {'ON' if s.get(gid, 'welcome_enabled') else 'OFF'}", value=f"Channel: {f'<#{wc}>' if wc else 'not set'}\nEmbed: {s.get(gid, 'welcome_embed')}\n{utils.truncate(s.get(gid, 'welcome_message'), 400)}", inline=False)
        e.add_field(name=f"Goodbye — {'ON' if s.get(gid, 'goodbye_enabled') else 'OFF'}", value=f"Channel: {f'<#{gc}>' if gc else 'not set'}\n{utils.truncate(s.get(gid, 'goodbye_message'), 400)}", inline=False)
        e.add_field(name="Variables", value=VARIABLES, inline=False)
        e.set_footer(text=f"{ctx.clean_prefix}welcome setup/test/message/title/color/embed/toggle • {ctx.clean_prefix}welcome goodbye channel/message/toggle/test")
        await ctx.send(embed=e)

    @welcome.command(name="test", help="Send a test welcome message for yourself.")
    @gate("mod_roles", "manage_guild")
    async def welcome_test(self, ctx):
        if not await self.send_message(ctx.author, "welcome"):
            return await ctx.send(embed=utils.error(f"I couldn't send it. Set a channel with `{ctx.clean_prefix}welcome setup #channel` and check my permissions."))
        await ctx.send(embed=utils.success("Test welcome message sent."))

    @welcome.command(name="message", usage="<text>", help="Set the welcome message text.", extras={"examples": ["!welcome message Hey {user}, welcome to {server}!"]})
    @gate("mod_roles", "manage_guild")
    async def welcome_message(self, ctx, *, text: str):
        if len(text) > 1000:
            return await ctx.send(embed=utils.error("Messages can be at most 1000 characters."))
        await self.bot.settings.set(ctx.guild.id, "welcome_message", text)
        await ctx.send(embed=utils.success("Welcome message updated."))

    @welcome.command(name="title", usage="<text>", help="Set the welcome embed title (variables allowed).")
    @gate("mod_roles", "manage_guild")
    async def welcome_title(self, ctx, *, text: str):
        await self.bot.settings.set(ctx.guild.id, "welcome_title", utils.truncate(text, 200))
        await ctx.send(embed=utils.success("Welcome title updated."))

    @welcome.command(name="color", usage="<hex or name>", help="Set the welcome embed color.", extras={"examples": ["!welcome color #57F287"]})
    @gate("mod_roles", "manage_guild")
    async def welcome_color(self, ctx, color: str):
        try:
            value = utils.parse_color(color)
        except ValueError as exc:
            return await ctx.send(embed=utils.error(str(exc)))
        await self.bot.settings.set(ctx.guild.id, "welcome_color", value)
        await ctx.send(embed=discord.Embed(description="✅ Welcome color updated.", color=value))

    @welcome.command(name="embed", usage="<on|off>", help="Choose whether the welcome message is an embed or plain text.")
    @gate("mod_roles", "manage_guild")
    async def welcome_embed(self, ctx, state: bool):
        await self.bot.settings.set(ctx.guild.id, "welcome_embed", state)
        await ctx.send(embed=utils.success(f"Welcome embeds are now **{'on' if state else 'off'}**."))

    @welcome.command(name="toggle", help="Turn welcome messages on or off.")
    @gate("mod_roles", "manage_guild")
    async def welcome_toggle(self, ctx):
        new = not self.bot.settings.get(ctx.guild.id, "welcome_enabled")
        await self.bot.settings.set(ctx.guild.id, "welcome_enabled", new)
        await ctx.send(embed=utils.success(f"Welcome messages are now **{'enabled' if new else 'disabled'}**."))

    @welcome.group(name="goodbye", invoke_without_command=True, usage="", help="Configure goodbye messages.")
    @gate("mod_roles", "manage_guild")
    async def goodbye(self, ctx):
        await ctx.send(embed=utils.command_usage_embed(ctx, ctx.command))

    @goodbye.command(name="channel", usage="[channel]", help="Set the goodbye channel and enable goodbye messages.")
    @gate("mod_roles", "manage_guild")
    async def goodbye_channel(self, ctx, channel: Optional[discord.TextChannel] = None):
        channel = channel or ctx.channel
        if not channel.permissions_for(ctx.guild.me).send_messages:
            return await ctx.send(embed=utils.error(f"I can't send messages in {channel.mention}."))
        await self.bot.settings.set(ctx.guild.id, "goodbye_channel", channel.id)
        await self.bot.settings.set(ctx.guild.id, "goodbye_enabled", True)
        await ctx.send(embed=utils.success(f"Goodbye messages enabled in {channel.mention}."))

    @goodbye.command(name="message", usage="<text>", help="Set the goodbye message.", extras={"examples": ["!welcome goodbye message Goodbye {username}!"]})
    @gate("mod_roles", "manage_guild")
    async def goodbye_message(self, ctx, *, text: str):
        if len(text) > 1000:
            return await ctx.send(embed=utils.error("Messages can be at most 1000 characters."))
        await self.bot.settings.set(ctx.guild.id, "goodbye_message", text)
        await ctx.send(embed=utils.success("Goodbye message updated."))

    @goodbye.command(name="toggle", help="Turn goodbye messages on or off.")
    @gate("mod_roles", "manage_guild")
    async def goodbye_toggle(self, ctx):
        new = not self.bot.settings.get(ctx.guild.id, "goodbye_enabled")
        await self.bot.settings.set(ctx.guild.id, "goodbye_enabled", new)
        await ctx.send(embed=utils.success(f"Goodbye messages are now **{'enabled' if new else 'disabled'}**."))

    @goodbye.command(name="test", help="Send a test goodbye message for yourself.")
    @gate("mod_roles", "manage_guild")
    async def goodbye_test(self, ctx):
        ok = await self.send_message(ctx.author, "goodbye")
        await ctx.send(embed=utils.success("Test goodbye message sent.") if ok else utils.error("I couldn't send it. Set a goodbye channel first."))

    # --------------------------------------------------------------- autoroles
    @commands.group(name="autorole", aliases=["autoroles"], invoke_without_command=True, usage="", help="Roles given automatically to new members.", extras={"examples": ["!autorole add @Member"]})
    @gate("mod_roles", "manage_roles")
    async def autorole(self, ctx):
        await ctx.send(embed=utils.command_usage_embed(ctx, ctx.command))

    @autorole.command(name="add", usage="<role>", help="Add a role to assign to every new member.", extras={"examples": ["!autorole add @Member"]})
    @gate("mod_roles", "manage_roles")
    async def autorole_add(self, ctx, role: discord.Role):
        if role.managed or role.is_default() or role >= ctx.guild.me.top_role:
            return await ctx.send(embed=utils.error("I can't assign that role (managed, @everyone, or above my highest role)."))
        if ctx.author.id != ctx.guild.owner_id and role >= ctx.author.top_role:
            return await ctx.send(embed=utils.error("You can't add a role equal to or above your highest role."))
        if await self.bot.db.fetchval("SELECT COUNT(*) FROM autoroles WHERE guild_id = ?", (ctx.guild.id,), 0) >= 10:
            return await ctx.send(embed=utils.error("You can have at most 10 automatic roles."))
        await self.bot.db.execute("INSERT INTO autoroles (guild_id, role_id) VALUES (?, ?) ON CONFLICT DO NOTHING", (ctx.guild.id, role.id))
        await ctx.send(embed=utils.success(f"New members will now receive {role.mention}."))

    @autorole.command(name="remove", usage="<role>", help="Stop assigning a role to new members.")
    @gate("mod_roles", "manage_roles")
    async def autorole_remove(self, ctx, role: discord.Role):
        res = await self.bot.db.execute("DELETE FROM autoroles WHERE guild_id = ? AND role_id = ?", (ctx.guild.id, role.id))
        await ctx.send(embed=utils.success(f"{role.mention} removed from automatic roles.") if res.rowcount else utils.error("That role isn't an automatic role."))

    @autorole.command(name="list", help="Show the automatic roles.")
    @gate("mod_roles", "manage_roles")
    async def autorole_list(self, ctx):
        rows = await self.bot.db.fetchall("SELECT role_id FROM autoroles WHERE guild_id = ?", (ctx.guild.id,))
        text = "\n".join(f"<@&{r['role_id']}>" for r in rows) or "No automatic roles configured."
        await ctx.send(embed=discord.Embed(title="Automatic roles", description=text, color=utils.BRAND))

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role):
        await self.bot.db.execute("DELETE FROM autoroles WHERE guild_id = ? AND role_id = ?", (role.guild.id, role.id))


async def setup(bot):
    await bot.add_cog(Welcome(bot))
