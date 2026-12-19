import platform
import time
from typing import Optional, Union

import discord
from discord.ext import commands

from core import utils


class Info(commands.Cog):
    category = "Utility"
    emoji = "ℹ️"
    description = "Server, user, role, channel and bot information."

    def __init__(self, bot):
        self.bot = bot

    @commands.command(aliases=["si", "guildinfo"], help="Show information about this server.", extras={"examples": ["!serverinfo"]})
    async def serverinfo(self, ctx):
        g = ctx.guild
        e = discord.Embed(title=g.name, description=g.description, color=utils.BRAND)
        if g.icon:
            e.set_thumbnail(url=g.icon.url)
        if g.banner:
            e.set_image(url=g.banner.url)
        e.add_field(name="Owner", value=f"<@{g.owner_id}>")
        e.add_field(name="Created", value=discord.utils.format_dt(g.created_at, "D"))
        e.add_field(name="ID", value=f"`{g.id}`")
        e.add_field(name="Members", value=f"{g.member_count} ({sum(1 for m in g.members if m.bot)} bots)")
        e.add_field(name="Channels", value=f"💬 {len(g.text_channels)} • 🔊 {len(g.voice_channels)} • 📁 {len(g.categories)}")
        e.add_field(name="Roles", value=str(len(g.roles) - 1))
        e.add_field(name="Boosts", value=f"Level {g.premium_tier} ({g.premium_subscription_count})")
        e.add_field(name="Verification", value=str(g.verification_level).title())
        e.add_field(name="Emojis", value=f"{len(g.emojis)}/{g.emoji_limit}")
        await ctx.send(embed=e)

    @commands.command(aliases=["ui", "whois"], usage="[user]", help="Show information about a member or user.", extras={"examples": ["!userinfo @User", "!userinfo"]})
    async def userinfo(self, ctx, user: Optional[Union[discord.Member, discord.User]] = None):
        user = user or ctx.author
        e = discord.Embed(title=str(user), color=user.color if isinstance(user, discord.Member) and user.color.value else utils.BRAND)
        e.set_thumbnail(url=user.display_avatar.url)
        e.add_field(name="ID", value=f"`{user.id}`")
        e.add_field(name="Mention", value=user.mention)
        e.add_field(name="Bot", value="Yes" if user.bot else "No")
        e.add_field(name="Account created", value=discord.utils.format_dt(user.created_at, "D") + f" ({discord.utils.format_dt(user.created_at, 'R')})", inline=False)
        if isinstance(user, discord.Member):
            if user.joined_at:
                e.add_field(name="Joined server", value=discord.utils.format_dt(user.joined_at, "D") + f" ({discord.utils.format_dt(user.joined_at, 'R')})", inline=False)
            roles = [r.mention for r in reversed(user.roles) if r != ctx.guild.default_role]
            e.add_field(name=f"Roles ({len(roles)})", value=utils.truncate(" ".join(roles) or "None", 1000), inline=False)
            if user.timed_out_until and user.timed_out_until > utils.utcnow():
                e.add_field(name="Timed out until", value=discord.utils.format_dt(user.timed_out_until, "R"))
        await ctx.send(embed=e)

    @commands.command(aliases=["av", "pfp"], usage="[user]", help="Show a user's avatar in full size.", extras={"examples": ["!avatar @User"]})
    async def avatar(self, ctx, user: Optional[Union[discord.Member, discord.User]] = None):
        user = user or ctx.author
        e = discord.Embed(title=f"{user.display_name}'s avatar", color=utils.BRAND)
        e.set_image(url=user.display_avatar.with_size(1024).url)
        e.description = f"[PNG]({user.display_avatar.with_format('png').url}) • [JPG]({user.display_avatar.with_format('jpg').url}) • [WEBP]({user.display_avatar.with_format('webp').url})"
        await ctx.send(embed=e)

    @commands.command(aliases=["ri"], usage="<role>", help="Show information about a role.", extras={"examples": ["!roleinfo @Moderator"]})
    async def roleinfo(self, ctx, role: discord.Role):
        e = discord.Embed(title=role.name, color=role.color if role.color.value else utils.BRAND)
        e.add_field(name="ID", value=f"`{role.id}`")
        e.add_field(name="Color", value=str(role.color))
        e.add_field(name="Members", value=str(len(role.members)))
        e.add_field(name="Position", value=str(role.position))
        e.add_field(name="Created", value=discord.utils.format_dt(role.created_at, "D"))
        e.add_field(name="Hoisted / Mentionable", value=f"{'Yes' if role.hoist else 'No'} / {'Yes' if role.mentionable else 'No'}")
        keys = [p.replace("_", " ").title() for p, v in role.permissions if v]
        e.add_field(name="Key permissions", value=utils.truncate(", ".join(keys) if keys else "None", 1000), inline=False)
        await ctx.send(embed=e)

    @commands.command(aliases=["ci"], usage="[channel]", help="Show information about a channel.", extras={"examples": ["!channelinfo #general"]})
    async def channelinfo(self, ctx, channel: Optional[Union[discord.TextChannel, discord.VoiceChannel, discord.CategoryChannel, discord.ForumChannel, discord.StageChannel]] = None):
        channel = channel or ctx.channel
        e = discord.Embed(title=f"#{channel.name}", color=utils.BRAND)
        e.add_field(name="ID", value=f"`{channel.id}`")
        e.add_field(name="Type", value=str(channel.type).replace("_", " ").title())
        e.add_field(name="Created", value=discord.utils.format_dt(channel.created_at, "D"))
        if getattr(channel, "category", None):
            e.add_field(name="Category", value=channel.category.name)
        if isinstance(channel, discord.TextChannel):
            e.add_field(name="Slowmode", value=f"{channel.slowmode_delay}s")
            e.add_field(name="NSFW", value="Yes" if channel.is_nsfw() else "No")
            if channel.topic:
                e.add_field(name="Topic", value=utils.truncate(channel.topic, 1000), inline=False)
        if isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
            e.add_field(name="Bitrate", value=f"{channel.bitrate // 1000} kbps")
            e.add_field(name="User limit", value=str(channel.user_limit or "∞"))
        await ctx.send(embed=e)

    @commands.command(aliases=["mc"], help="Show the member count.", extras={"examples": ["!membercount"]})
    async def membercount(self, ctx):
        g = ctx.guild
        bots = sum(1 for m in g.members if m.bot)
        e = discord.Embed(title=f"{g.name} members", color=utils.BRAND)
        e.add_field(name="Total", value=str(g.member_count))
        e.add_field(name="Humans", value=str((g.member_count or 0) - bots))
        e.add_field(name="Bots", value=str(bots))
        await ctx.send(embed=e)

    @commands.command(aliases=["about", "stats"], help="Show information about the bot.", extras={"examples": ["!botinfo"]})
    async def botinfo(self, ctx):
        e = discord.Embed(title=f"{self.bot.user.name}", description="A community management bot: moderation, logging, giveaways, polls, leveling and more.", color=utils.BRAND)
        e.set_thumbnail(url=self.bot.user.display_avatar.url)
        e.add_field(name="Servers", value=str(len(self.bot.guilds)))
        e.add_field(name="Users", value=str(sum(g.member_count or 0 for g in self.bot.guilds)))
        e.add_field(name="Commands", value=str(len({c.qualified_name for c in self.bot.walk_commands()})))
        e.add_field(name="Latency", value=f"{round(self.bot.latency * 1000)} ms")
        e.add_field(name="Uptime", value=utils.format_duration(time.time() - self.bot.started_at))
        e.add_field(name="Versions", value=f"Python {platform.python_version()} • discord.py {discord.__version__}")
        e.set_footer(text=f"Use {ctx.clean_prefix}help to get started")
        await ctx.send(embed=e)


async def setup(bot):
    await bot.add_cog(Info(bot))
