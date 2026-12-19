import logging
from typing import Optional

import discord
from discord.ext import commands

from core import ui, utils
from core.checks import gate

log = logging.getLogger(__name__)


class Announce(commands.Cog):
    category = "Utility"
    emoji = "📣"
    description = "Staff announcements, say and DM tools."

    def __init__(self, bot):
        self.bot = bot

    @staticmethod
    def _mentions(ctx, roles, everyone: bool) -> discord.AllowedMentions:
        can = ctx.author.guild_permissions.mention_everyone
        return discord.AllowedMentions(everyone=everyone and can, roles=[r for r in roles if can or r.mentionable], users=True)

    @commands.command(usage="[channel] <title | message> [--ping @role|@everyone] [--color #hex] [--image url]",
                      help="Publish a formatted announcement embed. Put a title before `|` (optional).",
                      extras={"examples": ["!announce #news Update | We launched v2!", "!announce #news Maintenance tonight --ping @everyone --color red"]})
    @gate("embed_roles", "manage_messages")
    @commands.bot_has_permissions(embed_links=True)
    async def announce(self, ctx, channel: Optional[discord.TextChannel] = None, *, text: str):
        channel = channel or ctx.channel
        body, flags = utils.split_flags(text, ["ping", "color", "image"])
        title, _, message = body.partition("|") if "|" in body else ("", "", body)
        title, message = title.strip(), message.strip()
        if not message and not title:
            return await ctx.send(embed=utils.error("Write a message to announce."))
        if not message:
            title, message = "", title
        try:
            color = utils.parse_color(flags["color"]) if flags.get("color") else utils.BRAND
        except ValueError as exc:
            return await ctx.send(embed=utils.error(str(exc)))
        if flags.get("image") and not utils.is_url(flags["image"]):
            return await ctx.send(embed=utils.error("`--image` must be an http(s) link."))
        perms_me, perms_user = channel.permissions_for(ctx.guild.me), channel.permissions_for(ctx.author)
        if not (perms_me.send_messages and perms_me.embed_links and perms_user.send_messages):
            return await ctx.send(embed=utils.error(f"Either you or I can't send embeds in {channel.mention}."))
        everyone, roles, ping_text = False, [], ""
        if flags.get("ping"):
            tokens = flags["ping"].split()
            if any(t.lower() in ("@everyone", "everyone", "@here", "here") for t in tokens):
                everyone, ping_text = True, "@everyone" if any("everyone" in t.lower() for t in tokens) else "@here"
            roles = await utils.parse_roles(ctx, " ".join(t for t in tokens if "everyone" not in t.lower() and "here" not in t.lower()))
            ping_text = (ping_text + " " + " ".join(r.mention for r in roles)).strip()
            allowed = ctx.author.guild_permissions.mention_everyone
            if (everyone or any(not r.mentionable for r in roles)) and not allowed:
                return await ctx.send(embed=utils.error("You need the **Mention Everyone** permission to ping @everyone/@here or unmentionable roles."))
        e = discord.Embed(title=title or None, description=utils.truncate(message, 4000), color=color, timestamp=utils.utcnow())
        e.set_footer(text=f"Announcement by {ctx.author.display_name}", icon_url=ctx.author.display_avatar.url)
        if flags.get("image"):
            e.set_image(url=flags["image"])
        await channel.send(content=ping_text or None, embed=e, allowed_mentions=self._mentions(ctx, roles, everyone))
        await ctx.send(embed=utils.success(f"Announcement sent to {channel.mention}."))

    @commands.command(usage="[channel] <message>", help="Make the bot send a plain message. Mentions are only parsed if you have Mention Everyone.", extras={"examples": ["!say Hello everyone!", "!say #general Welcome!"]})
    @gate("embed_roles", "manage_messages")
    async def say(self, ctx, channel: Optional[discord.TextChannel] = None, *, message: str):
        channel = channel or ctx.channel
        if not (channel.permissions_for(ctx.author).send_messages and channel.permissions_for(ctx.guild.me).send_messages):
            return await ctx.send(embed=utils.error(f"Either you or I can't send messages in {channel.mention}."))
        can = ctx.author.guild_permissions.mention_everyone
        await channel.send(utils.truncate(message, 2000), allowed_mentions=discord.AllowedMentions(everyone=can, roles=can, users=True))
        try:
            await ctx.message.delete()
        except discord.HTTPException:
            pass

    @commands.command(usage="<user> <message>", help="Send a staff DM to a member (shown as coming from this server's staff).", extras={"examples": ["!dm @User Please check the rules channel."]})
    @gate("mod_roles", "manage_messages")
    async def dm(self, ctx, member: discord.Member, *, message: str):
        if member.bot:
            return await ctx.send(embed=utils.error("I can't DM bots."))
        e = discord.Embed(title=f"Message from the {ctx.guild.name} staff", description=utils.truncate(message, 3500), color=utils.BRAND, timestamp=utils.utcnow())
        e.set_footer(text=f"Sent by {ctx.author} • You can't reply to this message", icon_url=ctx.guild.icon.url if ctx.guild.icon else None)
        try:
            await member.send(embed=e)
        except discord.Forbidden:
            return await ctx.send(embed=utils.error("That member has DMs disabled."))
        self.bot.dispatch("config_change", ctx.guild, ctx.author, f"Staff DM sent to {member.mention}: {utils.truncate(message, 200)}")
        await ctx.send(embed=utils.success(f"DM sent to **{member}**."))


async def setup(bot):
    await bot.add_cog(Announce(bot))
