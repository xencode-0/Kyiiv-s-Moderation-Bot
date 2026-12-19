import json
import logging
import re
from typing import Optional

import discord
from discord import ui as dui
from discord.ext import commands

from core import ui, utils
from core.checks import gate, can_use

log = logging.getLogger(__name__)
NAME_RE = re.compile(r"[A-Za-z0-9_\- ]{1,32}")
DEFAULT = {"title": "New embed", "description": "Use the buttons below to edit this embed.", "color": utils.BRAND}


def build_embed(data: dict) -> discord.Embed:
    e = discord.Embed(title=data.get("title") or None, description=data.get("description") or None,
                      url=data.get("url") or None, color=data.get("color", utils.BRAND))
    if data.get("author_name"):
        e.set_author(name=data["author_name"], icon_url=data.get("author_icon") or None)
    if data.get("footer_text"):
        e.set_footer(text=data["footer_text"], icon_url=data.get("footer_icon") or None)
    if data.get("thumbnail"):
        e.set_thumbnail(url=data["thumbnail"])
    if data.get("image"):
        e.set_image(url=data["image"])
    if data.get("timestamp"):
        e.timestamp = utils.utcnow()
    for f in data.get("fields", []):
        e.add_field(name=f["name"], value=f["value"], inline=f.get("inline", False))
    return e


def embed_to_data(e: discord.Embed) -> dict:
    data = {"title": e.title or "", "description": e.description or "", "url": e.url or "",
            "color": e.color.value if e.color else utils.BRAND, "timestamp": e.timestamp is not None,
            "author_name": e.author.name if e.author else "", "author_icon": (e.author.icon_url or "") if e.author else "",
            "footer_text": e.footer.text if e.footer else "", "footer_icon": (e.footer.icon_url or "") if e.footer else "",
            "thumbnail": e.thumbnail.url if e.thumbnail else "", "image": e.image.url if e.image else "",
            "fields": [{"name": f.name, "value": f.value, "inline": f.inline} for f in e.fields]}
    return data


def validate(data: dict) -> Optional[str]:
    e = build_embed(data)
    if not (data.get("title") or data.get("description") or data.get("fields") or data.get("image") or data.get("thumbnail") or data.get("author_name") or data.get("footer_text")):
        return "The embed is empty. Add a title, description, field or image first."
    if len(e) > 6000:
        return "The embed is over Discord's 6000 character limit."
    return None


class EmbedDesigner(ui.OwnedView):
    def __init__(self, ctx, data: Optional[dict] = None, *, target: Optional[discord.Message] = None):
        super().__init__(ctx.author.id, timeout=900)
        self.ctx = ctx
        self.bot = ctx.bot
        self.data = data or dict(DEFAULT)
        self.data.setdefault("fields", [])
        self.target = target
        self.channel = target.channel if target else ctx.channel
        if target:
            self.send_btn.label = "Save changes"
        self.channel_select.placeholder = f"Destination: #{self.channel.name}" if not target else "Editing existing message"
        self.channel_select.disabled = target is not None

    def preview(self) -> discord.Embed:
        return build_embed(self.data)

    async def refresh(self, interaction: discord.Interaction):
        await interaction.response.edit_message(content=self._header(), embed=self.preview(), view=self)

    def _header(self) -> str:
        return "🎨 **Embed designer** — edit with the buttons, pick a channel, then send. Only you can use this menu."

    async def _modal(self, interaction, title, specs, handler):
        async def cb(inter, values):
            err = handler(values)
            if err:
                return await inter.response.send_message(embed=utils.error(err), ephemeral=True)
            problem = validate(self.data) if (self.data.get("title") or self.data.get("description") or self.data.get("fields")) else None
            if problem and "over" in problem:
                return await inter.response.send_message(embed=utils.error(problem), ephemeral=True)
            await self.refresh(inter)
        await interaction.response.send_modal(ui.FieldsModal(title, specs, cb))

    # ----------------------------------------------------------- row 0
    @dui.button(label="Title & Description", style=discord.ButtonStyle.primary, row=0)
    async def b_text(self, interaction, button):
        P = discord.TextStyle.paragraph
        specs = [{"key": "title", "label": "Title", "required": False, "max_length": 256, "default": self.data.get("title")},
                 {"key": "description", "label": "Description", "style": P, "required": False, "max_length": 4000, "default": self.data.get("description")}]
        def handler(v):
            self.data["title"], self.data["description"] = v["title"], v["description"]
        await self._modal(interaction, "Title & Description", specs, handler)

    @dui.button(label="Color & URL", style=discord.ButtonStyle.primary, row=0)
    async def b_color(self, interaction, button):
        specs = [{"key": "color", "label": "Color (hex or name)", "required": False, "max_length": 20, "placeholder": "#5865F2 or red", "default": f"#{self.data.get('color', utils.BRAND):06x}"},
                 {"key": "url", "label": "Title link URL", "required": False, "max_length": 300, "default": self.data.get("url")}]
        def handler(v):
            try:
                if v["color"]:
                    self.data["color"] = utils.parse_color(v["color"])
            except ValueError as exc:
                return str(exc)
            if v["url"] and not utils.is_url(v["url"]):
                return "The title link must start with http:// or https://"
            self.data["url"] = v["url"]
        await self._modal(interaction, "Color & URL", specs, handler)

    @dui.button(label="Author", style=discord.ButtonStyle.primary, row=0)
    async def b_author(self, interaction, button):
        specs = [{"key": "name", "label": "Author name", "required": False, "max_length": 256, "default": self.data.get("author_name")},
                 {"key": "icon", "label": "Author icon URL", "required": False, "max_length": 300, "default": self.data.get("author_icon")}]
        def handler(v):
            if v["icon"] and not utils.is_url(v["icon"]):
                return "The icon must be an http(s) URL."
            self.data["author_name"], self.data["author_icon"] = v["name"], v["icon"]
        await self._modal(interaction, "Author", specs, handler)

    @dui.button(label="Footer", style=discord.ButtonStyle.primary, row=0)
    async def b_footer(self, interaction, button):
        specs = [{"key": "text", "label": "Footer text", "required": False, "max_length": 2048, "default": self.data.get("footer_text")},
                 {"key": "icon", "label": "Footer icon URL", "required": False, "max_length": 300, "default": self.data.get("footer_icon")}]
        def handler(v):
            if v["icon"] and not utils.is_url(v["icon"]):
                return "The icon must be an http(s) URL."
            self.data["footer_text"], self.data["footer_icon"] = v["text"], v["icon"]
        await self._modal(interaction, "Footer", specs, handler)

    @dui.button(label="Images", style=discord.ButtonStyle.primary, row=0)
    async def b_images(self, interaction, button):
        specs = [{"key": "thumbnail", "label": "Thumbnail URL (small, top right)", "required": False, "max_length": 300, "default": self.data.get("thumbnail")},
                 {"key": "image", "label": "Large image URL", "required": False, "max_length": 300, "default": self.data.get("image")}]
        def handler(v):
            for key in ("thumbnail", "image"):
                if v[key] and not utils.is_url(v[key]):
                    return "Image links must start with http:// or https://"
            self.data["thumbnail"], self.data["image"] = v["thumbnail"], v["image"]
        await self._modal(interaction, "Images", specs, handler)

    # ----------------------------------------------------------- row 1
    @dui.button(label="Add field", style=discord.ButtonStyle.secondary, row=1)
    async def b_addfield(self, interaction, button):
        if len(self.data["fields"]) >= 25:
            return await interaction.response.send_message(embed=utils.error("Embeds can have at most 25 fields."), ephemeral=True)
        specs = [{"key": "name", "label": "Field name", "max_length": 256},
                 {"key": "value", "label": "Field value", "style": discord.TextStyle.paragraph, "max_length": 1024},
                 {"key": "inline", "label": "Inline? (yes/no)", "required": False, "max_length": 3, "default": "no"}]
        def handler(v):
            self.data["fields"].append({"name": v["name"], "value": v["value"], "inline": v["inline"].lower() in ("yes", "y", "true", "1")})
        await self._modal(interaction, "Add field", specs, handler)

    @dui.button(label="Remove field", style=discord.ButtonStyle.secondary, row=1)
    async def b_rmfield(self, interaction, button):
        if not self.data["fields"]:
            return await interaction.response.send_message(embed=utils.error("There are no fields to remove."), ephemeral=True)
        listing = "\n".join(f"{i}. {f['name']}" for i, f in enumerate(self.data["fields"], 1))
        specs = [{"key": "n", "label": f"Field number (1-{len(self.data['fields'])}, or 'all')", "max_length": 4, "placeholder": utils.truncate(listing, 100)}]
        def handler(v):
            if v["n"].lower() == "all":
                self.data["fields"] = []
            elif v["n"].isdigit() and 1 <= int(v["n"]) <= len(self.data["fields"]):
                self.data["fields"].pop(int(v["n"]) - 1)
            else:
                return "Enter a valid field number."
        await self._modal(interaction, "Remove field", specs, handler)

    @dui.button(label="Timestamp: off", style=discord.ButtonStyle.secondary, row=1)
    async def b_timestamp(self, interaction, button):
        self.data["timestamp"] = not self.data.get("timestamp")
        button.label = f"Timestamp: {'on' if self.data['timestamp'] else 'off'}"
        await self.refresh(interaction)

    @dui.button(label="Save template", style=discord.ButtonStyle.success, row=1)
    async def b_template(self, interaction, button):
        specs = [{"key": "name", "label": "Template name", "max_length": 32, "placeholder": "e.g. rules, announcement"}]
        async def cb(inter, v):
            name = v["name"].lower()
            if not NAME_RE.fullmatch(name):
                return await inter.response.send_message(embed=utils.error("Names can use letters, numbers, spaces, `-` and `_` (max 32)."), ephemeral=True)
            count = await self.bot.db.fetchval("SELECT COUNT(*) FROM embed_templates WHERE guild_id = ? AND name != ?", (inter.guild_id, name), 0)
            if count >= 50:
                return await inter.response.send_message(embed=utils.error("This server already has 50 templates."), ephemeral=True)
            await self.bot.db.execute(
                "INSERT INTO embed_templates (guild_id, name, data, created_by) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (guild_id, name) DO UPDATE SET data = excluded.data, created_by = excluded.created_by",
                (inter.guild_id, name, json.dumps(self.data), inter.user.id))
            await inter.response.send_message(embed=utils.success(f"Template **{name}** saved. Send it with `{self.ctx.clean_prefix}embed send {name} #channel`."), ephemeral=True)
        await interaction.response.send_modal(ui.FieldsModal("Save template", specs, cb))

    # ----------------------------------------------------------- row 2/3
    @dui.select(cls=dui.ChannelSelect, channel_types=[discord.ChannelType.text, discord.ChannelType.news], placeholder="Destination channel", row=2)
    async def channel_select(self, interaction, select):
        channel = interaction.guild.get_channel(select.values[0].id)
        if channel is None:
            return await interaction.response.send_message(embed=utils.error("I can't see that channel."), ephemeral=True)
        self.channel = channel
        select.placeholder = f"Destination: #{channel.name}"
        await self.refresh(interaction)

    @dui.button(label="Send", style=discord.ButtonStyle.success, row=3)
    async def send_btn(self, interaction, button):
        problem = validate(self.data)
        if problem:
            return await interaction.response.send_message(embed=utils.error(problem), ephemeral=True)
        embed = self.preview()
        if self.target is not None:
            await self.target.edit(embed=embed)
            where = self.target.jump_url
        else:
            me, user = self.channel.permissions_for(interaction.guild.me), self.channel.permissions_for(interaction.user)
            if not (me.send_messages and me.embed_links):
                return await interaction.response.send_message(embed=utils.error(f"I need Send Messages and Embed Links in {self.channel.mention}."), ephemeral=True)
            if not user.send_messages:
                return await interaction.response.send_message(embed=utils.error(f"You can't send messages in {self.channel.mention}."), ephemeral=True)
            sent = await self.channel.send(embed=embed)
            where = sent.jump_url
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content=f"✅ Done! {where}", embed=embed, view=self)
        self.stop()

    @dui.button(label="Cancel", style=discord.ButtonStyle.danger, row=3)
    async def cancel_btn(self, interaction, button):
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content="Embed designer closed.", view=self)
        self.stop()


class Embeds(commands.Cog):
    category = "Embeds"
    emoji = "🎨"
    description = "Build, edit, save and send custom embeds without writing JSON."

    def __init__(self, bot):
        self.bot = bot

    async def _open(self, ctx, data=None, target=None):
        view = EmbedDesigner(ctx, data, target=target)
        view.message = await ctx.send(content=view._header(), embed=view.preview(), view=view)

    @commands.group(name="embed", invoke_without_command=True, usage="", help="Interactive embed builder. Use the subcommands below.", extras={"examples": ["!embed create"]})
    @gate("embed_roles", "manage_messages")
    async def embed(self, ctx):
        await ctx.send(embed=utils.command_usage_embed(ctx, ctx.command))

    @embed.command(name="create", help="Open the embed designer (buttons and forms, no JSON).", extras={"examples": ["!embed create"]})
    @gate("embed_roles", "manage_messages")
    async def embed_create(self, ctx):
        await self._open(ctx)

    @embed.command(name="edit", usage="<message link or ID>", help="Edit an embed the bot previously sent.", extras={"examples": ["!embed edit 123456789012345678"]})
    @gate("embed_roles", "manage_messages")
    async def embed_edit(self, ctx, message: discord.Message):
        if message.guild != ctx.guild or message.author.id != self.bot.user.id or not message.embeds:
            return await ctx.send(embed=utils.error("That must be a message with an embed that I sent in this server."))
        if not message.channel.permissions_for(ctx.author).send_messages:
            return await ctx.send(embed=utils.error("You can't send messages in that channel."))
        await self._open(ctx, embed_to_data(message.embeds[0]), message)

    @embed.command(name="send", usage="<template> [channel]", help="Send a saved template to a channel.", extras={"examples": ["!embed send rules #rules"]})
    @gate("embed_roles", "manage_messages")
    @commands.bot_has_permissions(embed_links=True)
    async def embed_send(self, ctx, name: str, channel: Optional[discord.TextChannel] = None):
        channel = channel or ctx.channel
        row = await self.bot.db.fetchone("SELECT data FROM embed_templates WHERE guild_id = ? AND name = ?", (ctx.guild.id, name.lower()))
        if not row:
            return await ctx.send(embed=utils.error(f"No template named `{name}`. See `{ctx.clean_prefix}embed template list`."))
        if not channel.permissions_for(ctx.author).send_messages or not channel.permissions_for(ctx.guild.me).send_messages:
            return await ctx.send(embed=utils.error(f"Either you or I can't send messages in {channel.mention}."))
        await channel.send(embed=build_embed(json.loads(row["data"])))
        if channel != ctx.channel:
            await ctx.send(embed=utils.success(f"Sent to {channel.mention}."))

    @embed.group(name="template", aliases=["templates"], invoke_without_command=True, usage="", help="Manage saved embed templates.")
    @gate("embed_roles", "manage_messages")
    async def template(self, ctx):
        await ctx.send(embed=utils.command_usage_embed(ctx, ctx.command))

    @template.command(name="list", help="List saved templates.")
    @gate("embed_roles", "manage_messages")
    async def template_list(self, ctx):
        rows = await self.bot.db.fetchall("SELECT name, created_by FROM embed_templates WHERE guild_id = ? ORDER BY name", (ctx.guild.id,))
        lines = [f"`{r['name']}` — by <@{r['created_by']}>" for r in rows]
        await ui.send_pages(ctx, ui.paginate_lines(lines, title="Embed templates", empty="No templates yet. Make one with the designer's **Save template** button."))

    async def _load(self, ctx, name):
        row = await self.bot.db.fetchone("SELECT data FROM embed_templates WHERE guild_id = ? AND name = ?", (ctx.guild.id, name.lower()))
        if not row:
            await ctx.send(embed=utils.error(f"No template named `{name}`."))
            return None
        return json.loads(row["data"])

    @template.command(name="show", usage="<name>", help="Preview a template.")
    @gate("embed_roles", "manage_messages")
    async def template_show(self, ctx, name: str):
        data = await self._load(ctx, name)
        if data:
            await ctx.send(embed=build_embed(data))

    @template.command(name="use", aliases=["load"], usage="<name>", help="Open a template in the designer to tweak and send.")
    @gate("embed_roles", "manage_messages")
    async def template_use(self, ctx, name: str):
        data = await self._load(ctx, name)
        if data:
            await self._open(ctx, data)

    @template.command(name="delete", usage="<name>", help="Delete a template.")
    @gate("embed_roles", "manage_messages")
    async def template_delete(self, ctx, name: str):
        res = await self.bot.db.execute("DELETE FROM embed_templates WHERE guild_id = ? AND name = ?", (ctx.guild.id, name.lower()))
        await ctx.send(embed=utils.success(f"Template `{name}` deleted.") if res.rowcount else utils.error("No such template."))


async def setup(bot):
    await bot.add_cog(Embeds(bot))
