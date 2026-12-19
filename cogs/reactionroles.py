import logging
import re
from typing import Optional

import discord
from discord.ext import commands

from core import ui, utils
from core.checks import gate

log = logging.getLogger(__name__)
TYPES = ("button", "reaction", "select")
NAME_RE = re.compile(r"[a-z0-9_-]{1,32}")


async def grant(bot, member: discord.Member, panel: dict, role_id: int, *, mode: str = "toggle") -> str:
    """Give/remove/toggle a panel role honoring max_roles. mode: toggle | add | remove. Returns a user message."""
    guild = member.guild
    role = guild.get_role(role_id)
    if role is None:
        return "❌ That role no longer exists."
    if role.managed or role >= guild.me.top_role:
        return f"❌ I can't manage {role.mention}. Ask an admin to move my role above it."
    has = role in member.roles
    if mode == "remove" or (mode == "toggle" and has):
        if has:
            await member.remove_roles(role, reason=f"Role panel '{panel['name']}'")
        return f"➖ Removed {role.mention}."
    if has:
        return f"You already have {role.mention}."
    if panel["max_roles"]:
        ids = {r["role_id"] for r in await bot.db.fetchall("SELECT role_id FROM rr_roles WHERE panel_id = ?", (panel["id"],))}
        held = [r for r in member.roles if r.id in ids]
        if len(held) >= panel["max_roles"]:
            if panel["max_roles"] == 1:  # swap behaviour
                await member.remove_roles(*held, reason=f"Role panel '{panel['name']}' swap")
            else:
                return f"❌ You can only have **{panel['max_roles']}** role(s) from this panel. Remove one first."
    await member.add_roles(role, reason=f"Role panel '{panel['name']}'")
    return f"➕ Added {role.mention}."


class RoleButton(discord.ui.DynamicItem[discord.ui.Button], template=r"rr:btn:(?P<panel>\d+):(?P<role>\d+)"):
    on_error = ui.dynamic_on_error

    def __init__(self, panel_id: int, role_id: int, label: str = "Role", emoji=None):
        super().__init__(discord.ui.Button(label=label[:80], emoji=emoji, style=discord.ButtonStyle.secondary, custom_id=f"rr:btn:{panel_id}:{role_id}"))
        self.panel_id, self.role_id = panel_id, role_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(int(match["panel"]), int(match["role"]))

    async def callback(self, interaction: discord.Interaction):
        bot = interaction.client
        panel = await bot.db.fetchone("SELECT * FROM rr_panels WHERE id = ?", (self.panel_id,))
        if not panel:
            return await interaction.response.send_message("This panel no longer exists.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        msg = await grant(bot, interaction.user, panel, self.role_id)
        await interaction.followup.send(msg, ephemeral=True)


class RoleSelect(discord.ui.DynamicItem[discord.ui.Select], template=r"rr:sel:(?P<panel>\d+)"):
    on_error = ui.dynamic_on_error

    def __init__(self, panel_id: int, options=None, max_values: int = 1):
        super().__init__(discord.ui.Select(custom_id=f"rr:sel:{panel_id}", placeholder="Choose your roles…", min_values=0,
                                           max_values=max(1, max_values), options=options or []))
        self.panel_id = panel_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(int(match["panel"]))

    async def callback(self, interaction: discord.Interaction):
        bot = interaction.client
        panel = await bot.db.fetchone("SELECT * FROM rr_panels WHERE id = ?", (self.panel_id,))
        if not panel:
            return await interaction.response.send_message("This panel no longer exists.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        chosen = {int(v) for v in interaction.data.get("values", [])}
        rows = await bot.db.fetchall("SELECT role_id FROM rr_roles WHERE panel_id = ?", (self.panel_id,))
        member, lines = interaction.user, []
        if panel["max_roles"] and len(chosen) > panel["max_roles"]:
            return await interaction.followup.send(f"❌ Choose at most **{panel['max_roles']}** role(s).", ephemeral=True)
        for row in rows:  # sync: selected -> add, unselected -> remove
            rid = row["role_id"]
            held = any(r.id == rid for r in member.roles)
            if rid in chosen and not held:
                lines.append(await grant(bot, member, {**panel, "max_roles": 0}, rid, mode="add"))
            elif rid not in chosen and held:
                lines.append(await grant(bot, member, panel, rid, mode="remove"))
        await interaction.followup.send("\n".join(lines) or "No changes.", ephemeral=True)


class ReactionRoles(commands.Cog):
    category = "Reaction Roles"
    emoji = "🎭"
    description = "Button, dropdown and emoji role panels that survive restarts."

    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_dynamic_items(RoleButton, RoleSelect)

    # ----------------------------------------------------------------- panels
    async def _panel(self, ctx, name: str) -> Optional[dict]:
        panel = await self.bot.db.fetchone("SELECT * FROM rr_panels WHERE guild_id = ? AND name = ?", (ctx.guild.id, name.lower()))
        if not panel:
            await ctx.send(embed=utils.error(f"No panel named `{name}`. See `{ctx.clean_prefix}reactionrole list`."))
        return panel

    async def _roles(self, panel_id: int):
        return await self.bot.db.fetchall("SELECT * FROM rr_roles WHERE panel_id = ?", (panel_id,))

    async def build(self, guild, panel: dict):
        rows = await self._roles(panel["id"])
        lines, view, options = [], discord.ui.View(timeout=None), []
        for r in rows:
            role = guild.get_role(r["role_id"])
            if role is None:
                continue
            label = r["label"] or role.name
            lines.append(f"{r['emoji'] + ' ' if r['emoji'] else ''}{role.mention}" + (f" — {r['label']}" if r["label"] else ""))
            if panel["type"] == "button":
                view.add_item(RoleButton(panel["id"], role.id, label, r["emoji"]))
            elif panel["type"] == "select":
                options.append(discord.SelectOption(label=label[:100], value=str(role.id), emoji=r["emoji"] or None))
        if panel["type"] == "select" and options:
            cap = panel["max_roles"] or len(options)
            view.add_item(RoleSelect(panel["id"], options, min(cap, len(options))))
        hint = {"button": "Click a button to toggle a role.", "select": "Pick roles from the menu. Deselect to remove.", "reaction": "React to get a role. Remove your reaction to lose it."}[panel["type"]]
        e = discord.Embed(title=panel["title"] or panel["name"].replace("-", " ").title(),
                          description=(panel["description"] + "\n\n" if panel["description"] else "") + ("\n".join(lines) or "*No roles yet.*"), color=utils.BRAND)
        footer = hint + (f" Max {panel['max_roles']} role(s)." if panel["max_roles"] else "")
        e.set_footer(text=footer)
        return e, (view if view.children else None), rows

    async def publish(self, guild, panel: dict, channel: Optional[discord.TextChannel] = None) -> discord.Message:
        """Send the panel (or edit it in place when it already exists in `channel`)."""
        embed, view, rows = await self.build(guild, panel)
        message = None
        if panel["message_id"] and panel["channel_id"] and (channel is None or channel.id == panel["channel_id"]):
            old_channel = guild.get_channel(panel["channel_id"])
            if old_channel:
                try:
                    message = await old_channel.fetch_message(panel["message_id"])
                    await message.edit(embed=embed, view=view)
                except discord.NotFound:
                    message = None
        if message is None:
            channel = channel or guild.get_channel(panel["channel_id"])
            if channel is None:
                raise utils.UserFacingError("I don't know where to send that panel. Give a channel.")
            message = await channel.send(embed=embed, view=view)
            await self.bot.db.execute("UPDATE rr_panels SET channel_id = ?, message_id = ? WHERE id = ?", (channel.id, message.id, panel["id"]))
        if panel["type"] == "reaction":
            for r in rows:
                if r["emoji"] and not any(str(x.emoji) == r["emoji"] for x in message.reactions):
                    await message.add_reaction(r["emoji"])
        return message

    async def _refresh(self, guild, panel_id: int):
        panel = await self.bot.db.fetchone("SELECT * FROM rr_panels WHERE id = ?", (panel_id,))
        if panel and panel["message_id"]:
            try:
                await self.publish(guild, panel)
            except (discord.HTTPException, utils.UserFacingError):
                pass

    # --------------------------------------------------------------- commands
    @commands.group(name="reactionrole", aliases=["rr", "rolepanel"], invoke_without_command=True, usage="", help="Create and manage role panels.", extras={"examples": ["!reactionrole create button colors"]})
    @gate("mod_roles", "manage_roles")
    async def reactionrole(self, ctx):
        await ctx.send(embed=utils.command_usage_embed(ctx, ctx.command))

    @reactionrole.command(name="create", usage="<button|reaction|select> <name> [max roles]", help="Create an empty role panel. Add roles, then `send` it.", extras={"examples": ["!reactionrole create button colors", "!reactionrole create select pings 2"]})
    @gate("mod_roles", "manage_roles")
    async def rr_create(self, ctx, kind: str, name: str, max_roles: int = 0):
        kind, name = kind.lower(), name.lower()
        if kind not in TYPES:
            return await ctx.send(embed=utils.error("Type must be `button`, `reaction` or `select`."))
        if not NAME_RE.fullmatch(name):
            return await ctx.send(embed=utils.error("Panel names can use a-z, 0-9, `-` and `_` (max 32)."))
        if not 0 <= max_roles <= 25:
            return await ctx.send(embed=utils.error("Max roles must be between 0 (unlimited) and 25."))
        if await self.bot.db.fetchval("SELECT COUNT(*) FROM rr_panels WHERE guild_id = ?", (ctx.guild.id,), 0) >= 50:
            return await ctx.send(embed=utils.error("This server already has 50 panels."))
        if await self.bot.db.fetchone("SELECT 1 AS x FROM rr_panels WHERE guild_id = ? AND name = ?", (ctx.guild.id, name)):
            return await ctx.send(embed=utils.error("A panel with that name already exists."))
        await self.bot.db.execute("INSERT INTO rr_panels (guild_id, name, type, max_roles) VALUES (?, ?, ?, ?)", (ctx.guild.id, name, kind, max_roles))
        p = ctx.clean_prefix
        await ctx.send(embed=utils.success(f"Panel **{name}** ({kind}) created. Add roles with `{p}reactionrole add {name} @Role <emoji|-> [label]`, then `{p}reactionrole send {name} #channel`."))

    @reactionrole.command(name="add", usage="<panel> <role> <emoji|-> [label]", help="Add a role to a panel. Use `-` for no emoji (not allowed on reaction panels).", extras={"examples": ["!reactionrole add colors @Red 🔴 Red team", "!reactionrole add pings @News -"]})
    @gate("mod_roles", "manage_roles")
    async def rr_add(self, ctx, panel_name: str, role: discord.Role, emoji: str, *, label: Optional[str] = None):
        panel = await self._panel(ctx, panel_name)
        if not panel:
            return
        if role.managed or role.is_default() or role >= ctx.guild.me.top_role:
            return await ctx.send(embed=utils.error("I can't assign that role (managed, @everyone, or above my highest role)."))
        if ctx.author.id != ctx.guild.owner_id and role >= ctx.author.top_role:
            return await ctx.send(embed=utils.error("You can't add a role that's equal to or above your highest role."))
        emoji = None if emoji == "-" else emoji
        if emoji:
            parsed = discord.PartialEmoji.from_str(emoji)
            if parsed.is_custom_emoji() and ctx.guild.get_emoji(parsed.id) is None:
                return await ctx.send(embed=utils.error("I can only use custom emojis from this server."))
        if panel["type"] == "reaction" and not emoji:
            return await ctx.send(embed=utils.error("Reaction panels need an emoji for every role."))
        rows = await self._roles(panel["id"])
        limit = 20 if panel["type"] == "reaction" else 25
        if len(rows) >= limit and not any(r["role_id"] == role.id for r in rows):
            return await ctx.send(embed=utils.error(f"This panel type supports at most {limit} roles."))
        if emoji and any(r["emoji"] == emoji and r["role_id"] != role.id for r in rows):
            return await ctx.send(embed=utils.error("That emoji is already used on this panel."))
        await self.bot.db.execute(
            "INSERT INTO rr_roles (panel_id, role_id, emoji, label) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (panel_id, role_id) DO UPDATE SET emoji = excluded.emoji, label = excluded.label",
            (panel["id"], role.id, emoji, utils.truncate(label, 80) if label else None))
        await self._refresh(ctx.guild, panel["id"])
        await ctx.send(embed=utils.success(f"Added {role.mention} to **{panel['name']}**."))

    @reactionrole.command(name="remove", usage="<panel> <role>", help="Remove a role from a panel.", extras={"examples": ["!reactionrole remove colors @Red"]})
    @gate("mod_roles", "manage_roles")
    async def rr_remove(self, ctx, panel_name: str, role: discord.Role):
        panel = await self._panel(ctx, panel_name)
        if not panel:
            return
        res = await self.bot.db.execute("DELETE FROM rr_roles WHERE panel_id = ? AND role_id = ?", (panel["id"], role.id))
        if not res.rowcount:
            return await ctx.send(embed=utils.error("That role isn't on the panel."))
        await self._refresh(ctx.guild, panel["id"])
        if panel["type"] == "reaction" and panel["message_id"]:
            await ctx.send(embed=utils.info("Removed. Old reactions on the message may need to be cleared manually."))
        else:
            await ctx.send(embed=utils.success(f"Removed {role.mention} from **{panel['name']}**."))

    @reactionrole.command(name="send", aliases=["post"], usage="<panel> [channel]", help="Post the panel (or update it in place if it was already posted).", extras={"examples": ["!reactionrole send colors #roles"]})
    @gate("mod_roles", "manage_roles")
    async def rr_send(self, ctx, panel_name: str, channel: Optional[discord.TextChannel] = None):
        panel = await self._panel(ctx, panel_name)
        if not panel:
            return
        if not await self._roles(panel["id"]):
            return await ctx.send(embed=utils.error("Add at least one role first."))
        channel = channel or ctx.channel
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.send_messages and perms.embed_links and perms.add_reactions):
            return await ctx.send(embed=utils.error(f"I need Send Messages, Embed Links and Add Reactions in {channel.mention}."))
        try:
            message = await self.publish(ctx.guild, panel, channel)
        except discord.HTTPException as exc:
            return await ctx.send(embed=utils.error(f"Discord rejected the panel (probably an invalid emoji): {utils.truncate(exc.text, 150)}"))
        await ctx.send(embed=utils.success(f"Panel posted: {message.jump_url}"))

    @reactionrole.command(name="edit", usage="<panel> <title|description|max> <value>", help="Edit a panel's title, description or maximum roles. Use `none` to clear text.", extras={"examples": ["!reactionrole edit colors title Pick your color", "!reactionrole edit colors max 1"]})
    @gate("mod_roles", "manage_roles")
    async def rr_edit(self, ctx, panel_name: str, field: str, *, value: str):
        panel = await self._panel(ctx, panel_name)
        if not panel:
            return
        field = field.lower()
        if field == "max":
            if not value.isdigit() or not 0 <= int(value) <= 25:
                return await ctx.send(embed=utils.error("Max must be a number from 0 to 25."))
            await self.bot.db.execute("UPDATE rr_panels SET max_roles = ? WHERE id = ?", (int(value), panel["id"]))
        elif field in ("title", "description"):
            text = None if value.lower() == "none" else value
            limit = 256 if field == "title" else 2000
            if text and len(text) > limit:
                return await ctx.send(embed=utils.error(f"The {field} can be at most {limit} characters."))
            await self.bot.db.execute(f"UPDATE rr_panels SET {field} = ? WHERE id = ?", (text, panel["id"]))
        else:
            return await ctx.send(embed=utils.error("Field must be `title`, `description` or `max`."))
        await self._refresh(ctx.guild, panel["id"])
        await ctx.send(embed=utils.success(f"Updated **{panel['name']}**."))

    @reactionrole.command(name="delete", usage="<panel>", help="Delete a panel and its message.", extras={"examples": ["!reactionrole delete colors"]})
    @gate("mod_roles", "manage_roles")
    async def rr_delete(self, ctx, panel_name: str):
        panel = await self._panel(ctx, panel_name)
        if not panel:
            return
        if self.bot.settings.get(ctx.guild.id, "confirm_actions") and not await ui.confirm(ctx, f"Delete panel **{panel['name']}**?"):
            return
        if panel["message_id"] and panel["channel_id"]:
            channel = ctx.guild.get_channel(panel["channel_id"])
            if channel:
                try:
                    await (await channel.fetch_message(panel["message_id"])).delete()
                except discord.HTTPException:
                    pass
        await self.bot.db.execute("DELETE FROM rr_panels WHERE id = ?", (panel["id"],))
        await ctx.send(embed=utils.success(f"Panel **{panel['name']}** deleted."))

    @reactionrole.command(name="list", help="List all panels in this server.")
    @gate("mod_roles", "manage_roles")
    async def rr_list(self, ctx):
        panels = await self.bot.db.fetchall("SELECT * FROM rr_panels WHERE guild_id = ? ORDER BY name", (ctx.guild.id,))
        lines = []
        for p in panels:
            roles = await self._roles(p["id"])
            where = f"<#{p['channel_id']}>" if p["message_id"] else "not posted"
            lines.append(f"**{p['name']}** • `{p['type']}` • {len(roles)} role(s) • max {p['max_roles'] or '∞'} • {where}")
        await ui.send_pages(ctx, ui.paginate_lines(lines, title="Role panels", empty="No panels yet. Create one with `reactionrole create`."))

    # --------------------------------------------------------------- reactions
    async def _reaction(self, payload, adding: bool):
        if not payload.guild_id or payload.user_id == self.bot.user.id:
            return
        panel = await self.bot.db.fetchone("SELECT * FROM rr_panels WHERE message_id = ? AND type = 'reaction'", (payload.message_id,))
        if not panel:
            return
        row = await self.bot.db.fetchone("SELECT role_id FROM rr_roles WHERE panel_id = ? AND emoji = ?", (panel["id"], str(payload.emoji)))
        guild = self.bot.get_guild(payload.guild_id)
        member = payload.member if adding and payload.member else (guild.get_member(payload.user_id) if guild else None)
        if row is None or member is None or member.bot:
            return
        try:
            result = await grant(self.bot, member, panel, row["role_id"], mode="add" if adding else "remove")
            if adding and result.startswith("❌"):
                channel = guild.get_channel(payload.channel_id)
                if channel:
                    await (await channel.fetch_message(payload.message_id)).remove_reaction(payload.emoji, member)
                try:
                    await member.send(result)
                except discord.HTTPException:
                    pass
        except discord.HTTPException:
            log.warning("Reaction role failed in guild %s", payload.guild_id)

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload):
        await self._reaction(payload, True)

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload):
        await self._reaction(payload, False)

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload):
        await self.bot.db.execute("UPDATE rr_panels SET message_id = NULL WHERE message_id = ?", (payload.message_id,))

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role):
        rows = await self.bot.db.fetchall("SELECT DISTINCT panel_id FROM rr_roles WHERE role_id = ?", (role.id,))
        await self.bot.db.execute("DELETE FROM rr_roles WHERE role_id = ?", (role.id,))
        for r in rows:
            await self._refresh(role.guild, r["panel_id"])


async def setup(bot):
    await bot.add_cog(ReactionRoles(bot))
