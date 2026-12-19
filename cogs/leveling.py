import logging
import random
import time
from typing import Optional, Union

import discord
from discord.ext import commands, tasks

from core import ui, utils
from core.checks import gate

log = logging.getLogger(__name__)


def xp_to_next(level: int) -> int:
    """XP needed to go from `level` to `level + 1`."""
    return 5 * level ** 2 + 50 * level + 100


def level_from_xp(xp: int) -> int:
    level = 0
    while xp >= xp_to_next(level):
        xp -= xp_to_next(level)
        level += 1
    return level


def progress(xp: int):
    """Return (level, xp into level, xp needed for next level)."""
    level = 0
    while xp >= xp_to_next(level):
        xp -= xp_to_next(level)
        level += 1
    return level, xp, xp_to_next(level)


def total_xp_for(level: int) -> int:
    return sum(xp_to_next(i) for i in range(level))


class Leveling(commands.Cog):
    category = "Leveling"
    emoji = "⭐"
    description = "Optional XP and level system with leaderboards and role rewards."

    def __init__(self, bot):
        self.bot = bot
        self._last_xp = {}
        self._last_text = {}

    async def cog_load(self):
        self.prune.start()

    async def cog_unload(self):
        self.prune.cancel()

    @tasks.loop(minutes=10)
    async def prune(self):
        cutoff = time.time() - 600
        for k in [k for k, t in self._last_xp.items() if t < cutoff]:
            self._last_xp.pop(k, None)
            self._last_text.pop(k, None)

    # ------------------------------------------------------------------ XP gain
    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author.bot or not message.guild or not isinstance(message.author, discord.Member):
            return
        s, gid = self.bot.settings, message.guild.id
        if not s.get(gid, "xp_enabled"):
            return
        if message.channel.id in s.get(gid, "xp_ignored_channels"):
            return
        ignored_roles = set(s.get(gid, "xp_ignored_roles"))
        if ignored_roles and any(r.id in ignored_roles for r in message.author.roles):
            return
        content = message.content.strip().lower()
        if len(content) < 4 or content.startswith(s.get(gid, "prefix")):
            return
        key, now = (gid, message.author.id), time.time()
        if now - self._last_xp.get(key, 0) < s.get(gid, "xp_cooldown") or self._last_text.get(key) == content:
            return
        self._last_xp[key], self._last_text[key] = now, content
        lo, hi = sorted((s.get(gid, "xp_min"), s.get(gid, "xp_max")))
        gained = max(1, int(random.randint(lo, hi) * s.get(gid, "xp_multiplier")))
        await self.bot.db.execute(
            "INSERT INTO levels (guild_id, user_id, xp, level, messages, last_xp) VALUES (?, ?, ?, 0, 1, ?) "
            "ON CONFLICT (guild_id, user_id) DO UPDATE SET xp = xp + excluded.xp, messages = messages + 1, last_xp = excluded.last_xp",
            (gid, message.author.id, gained, now))
        row = await self.bot.db.fetchone("SELECT xp, level FROM levels WHERE guild_id = ? AND user_id = ?", (gid, message.author.id))
        new_level = level_from_xp(row["xp"])
        if new_level != row["level"]:
            await self.bot.db.execute("UPDATE levels SET level = ? WHERE guild_id = ? AND user_id = ?", (new_level, gid, message.author.id))
            if new_level > row["level"]:
                await self._level_up(message, new_level)

    async def _level_up(self, message, level: int):
        member, s, gid = message.author, self.bot.settings, message.guild.id
        await self.apply_rewards(member, level)
        if not s.get(gid, "level_announce"):
            return
        cid = s.get(gid, "level_channel")
        channel = message.guild.get_channel(cid) if cid else message.channel
        if channel is None or not channel.permissions_for(message.guild.me).send_messages:
            return
        text = utils.render_template(s.get(gid, "level_message"), member, message.guild).replace("{level}", str(level))
        try:
            await channel.send(text, allowed_mentions=discord.AllowedMentions(users=[member]))
        except discord.HTTPException:
            pass

    async def apply_rewards(self, member: discord.Member, level: int):
        rows = await self.bot.db.fetchall("SELECT level, role_id FROM level_rewards WHERE guild_id = ? AND level <= ? ORDER BY level", (member.guild.id, level))
        if not rows:
            return
        stack = self.bot.settings.get(member.guild.id, "reward_stack")
        wanted = rows if stack else rows[-1:]
        all_ids = {r["role_id"] for r in await self.bot.db.fetchall("SELECT role_id FROM level_rewards WHERE guild_id = ?", (member.guild.id,))}
        give = [member.guild.get_role(r["role_id"]) for r in wanted]
        give = [r for r in give if r and r not in member.roles and not r.managed and r < member.guild.me.top_role]
        drop = [] if stack else [r for r in member.roles if r.id in all_ids and r.id != wanted[0]["role_id"] and r < member.guild.me.top_role]
        try:
            if give:
                await member.add_roles(*give, reason="Level reward")
            if drop:
                await member.remove_roles(*drop, reason="Level reward (non-stacking)")
        except discord.HTTPException:
            log.warning("Couldn't apply level rewards in guild %s", member.guild.id)

    # ---------------------------------------------------------------- commands
    async def _enabled(self, ctx) -> bool:
        if not self.bot.settings.get(ctx.guild.id, "xp_enabled"):
            await ctx.send(embed=utils.info(f"Leveling is disabled on this server. An admin can enable it with `{ctx.clean_prefix}levelconfig enable`."))
            return False
        return True

    @commands.command(aliases=["level", "xp"], usage="[user]", help="Show your level and XP progress.", extras={"examples": ["!rank", "!rank @User"]})
    async def rank(self, ctx, member: Optional[discord.Member] = None):
        if not await self._enabled(ctx):
            return
        member = member or ctx.author
        row = await self.bot.db.fetchone("SELECT * FROM levels WHERE guild_id = ? AND user_id = ?", (ctx.guild.id, member.id))
        xp = row["xp"] if row else 0
        level, into, need = progress(xp)
        pos = await self.bot.db.fetchval("SELECT COUNT(*) + 1 FROM levels WHERE guild_id = ? AND xp > ?", (ctx.guild.id, xp), 1)
        e = discord.Embed(title=member.display_name, color=member.color if member.color.value else utils.BRAND)
        e.set_thumbnail(url=member.display_avatar.url)
        e.add_field(name="Rank", value=f"#{pos}")
        e.add_field(name="Level", value=str(level))
        e.add_field(name="Total XP", value=f"{xp:,}")
        e.add_field(name="Progress", value=f"{utils.progress_bar(into / need, 16)} {into:,}/{need:,} XP", inline=False)
        if row:
            e.set_footer(text=f"{row['messages']:,} counted messages")
        await ctx.send(embed=e)

    @commands.command(aliases=["lb", "top"], help="Show the server XP leaderboard.", extras={"examples": ["!leaderboard"]})
    async def leaderboard(self, ctx):
        if not await self._enabled(ctx):
            return
        rows = await self.bot.db.fetchall("SELECT * FROM levels WHERE guild_id = ? ORDER BY xp DESC LIMIT 100", (ctx.guild.id,))
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        lines = [f"{medals.get(i, f'`#{i}`')} <@{r['user_id']}> • Level **{level_from_xp(r['xp'])}** • {r['xp']:,} XP" for i, r in enumerate(rows, 1)]
        await ui.send_pages(ctx, ui.paginate_lines(lines, title=f"🏆 {ctx.guild.name} leaderboard", empty="Nobody has earned XP yet."))

    @commands.command(help="Show how leveling works here and the role rewards.", extras={"examples": ["!levels"]})
    async def levels(self, ctx):
        s, gid = self.bot.settings, ctx.guild.id
        e = discord.Embed(title="⭐ Leveling", color=utils.BRAND)
        e.description = (f"Status: **{'enabled' if s.get(gid, 'xp_enabled') else 'disabled'}**\n"
                         f"Earn **{s.get(gid, 'xp_min')}-{s.get(gid, 'xp_max')} XP** per message (x{s.get(gid, 'xp_multiplier')}), at most once every **{s.get(gid, 'xp_cooldown')}s**.")
        rewards = await self.bot.db.fetchall("SELECT * FROM level_rewards WHERE guild_id = ? ORDER BY level", (gid,))
        e.add_field(name="Role rewards", value="\n".join(f"Level **{r['level']}** → <@&{r['role_id']}>" for r in rewards) or "None configured.", inline=False)
        e.add_field(name="XP needed", value="\n".join(f"Level {n} → {n + 1}: {xp_to_next(n):,} XP" for n in (0, 5, 10, 20)), inline=False)
        await ctx.send(embed=e)

    # ------------------------------------------------------------------ config
    @commands.group(name="levelconfig", aliases=["lvlconfig", "xpconfig"], invoke_without_command=True, usage="", help="Configure the leveling system.", extras={"examples": ["!levelconfig enable"]})
    @gate("mod_roles", "manage_guild")
    async def levelconfig(self, ctx):
        s, gid = self.bot.settings, ctx.guild.id
        ch, ign_c, ign_r = s.get(gid, "level_channel"), s.get(gid, "xp_ignored_channels"), s.get(gid, "xp_ignored_roles")
        e = discord.Embed(title="⭐ Leveling configuration", color=utils.BRAND)
        e.add_field(name="System", value="🟢 Enabled" if s.get(gid, "xp_enabled") else "🔴 Disabled")
        e.add_field(name="XP per message", value=f"{s.get(gid, 'xp_min')}-{s.get(gid, 'xp_max')} (x{s.get(gid, 'xp_multiplier')})")
        e.add_field(name="Cooldown", value=f"{s.get(gid, 'xp_cooldown')}s")
        e.add_field(name="Announcements", value=("on" if s.get(gid, "level_announce") else "off") + (f" in <#{ch}>" if ch else " (same channel)"))
        e.add_field(name="Reward roles", value="stack" if s.get(gid, "reward_stack") else "only highest")
        e.add_field(name="Level-up message", value=utils.truncate(s.get(gid, "level_message"), 200), inline=False)
        e.add_field(name="Ignored channels", value=" ".join(f"<#{c}>" for c in ign_c) or "none")
        e.add_field(name="Ignored roles", value=" ".join(f"<@&{r}>" for r in ign_r) or "none")
        p = ctx.clean_prefix
        e.set_footer(text=f"{p}levelconfig enable/disable/rate/cooldown/multiplier/ignore/announce/channel/message/stack/reward/setxp/reset")
        await ctx.send(embed=e)

    async def _set(self, ctx, key, value, text):
        await self.bot.settings.set(ctx.guild.id, key, value)
        await ctx.send(embed=utils.success(text))

    @levelconfig.command(name="enable", help="Turn the leveling system on.")
    @gate("mod_roles", "manage_guild")
    async def lc_enable(self, ctx):
        await self._set(ctx, "xp_enabled", True, "Leveling is now **enabled**.")

    @levelconfig.command(name="disable", help="Turn the leveling system off (data is kept).")
    @gate("mod_roles", "manage_guild")
    async def lc_disable(self, ctx):
        await self._set(ctx, "xp_enabled", False, "Leveling is now **disabled**. Existing XP is kept.")

    @levelconfig.command(name="rate", usage="<min> <max>", help="Set the XP range per message.", extras={"examples": ["!levelconfig rate 10 20"]})
    @gate("mod_roles", "manage_guild")
    async def lc_rate(self, ctx, minimum: int, maximum: int):
        if not (1 <= minimum <= maximum <= 500):
            return await ctx.send(embed=utils.error("Use 1 ≤ min ≤ max ≤ 500."))
        await self.bot.settings.set(ctx.guild.id, "xp_min", minimum)
        await self._set(ctx, "xp_max", maximum, f"XP per message is now **{minimum}-{maximum}**.")

    @levelconfig.command(name="cooldown", usage="<seconds>", help="Seconds between XP gains per member (5-3600).")
    @gate("mod_roles", "manage_guild")
    async def lc_cooldown(self, ctx, seconds: int):
        if not 5 <= seconds <= 3600:
            return await ctx.send(embed=utils.error("Cooldown must be 5-3600 seconds."))
        await self._set(ctx, "xp_cooldown", seconds, f"XP cooldown is now **{seconds}s**.")

    @levelconfig.command(name="multiplier", usage="<number>", help="Multiply all XP gains (0.1-10).", extras={"examples": ["!levelconfig multiplier 2"]})
    @gate("mod_roles", "manage_guild")
    async def lc_multiplier(self, ctx, value: float):
        if not 0.1 <= value <= 10:
            return await ctx.send(embed=utils.error("Multiplier must be between 0.1 and 10."))
        await self._set(ctx, "xp_multiplier", round(value, 2), f"XP multiplier is now **x{round(value, 2)}**.")

    @levelconfig.command(name="ignore", usage="<channel|role>", help="Toggle a channel or role that doesn't earn XP.", extras={"examples": ["!levelconfig ignore #bot-spam"]})
    @gate("mod_roles", "manage_guild")
    async def lc_ignore(self, ctx, target: Union[discord.TextChannel, discord.VoiceChannel, discord.Role]):
        key = "xp_ignored_roles" if isinstance(target, discord.Role) else "xp_ignored_channels"
        added = await self.bot.settings.toggle_in_list(ctx.guild.id, key, target.id)
        await ctx.send(embed=utils.success(f"{target.mention} {'no longer earns' if added else 'can earn'} XP."))

    @levelconfig.command(name="announce", usage="<on|off>", help="Turn level-up announcements on or off.")
    @gate("mod_roles", "manage_guild")
    async def lc_announce(self, ctx, state: bool):
        await self._set(ctx, "level_announce", state, f"Level-up announcements are **{'on' if state else 'off'}**.")

    @levelconfig.command(name="channel", usage="<channel|here|reset>", help="Where level-ups are announced (default: the message's channel).")
    @gate("mod_roles", "manage_guild")
    async def lc_channel(self, ctx, channel: Optional[discord.TextChannel] = None):
        if channel is None and ctx.message.content.split()[-1].lower() in ("reset", "here"):
            return await self._set(ctx, "level_channel", None, "Level-ups will be announced where members chat.")
        channel = channel or ctx.channel
        await self._set(ctx, "level_channel", channel.id, f"Level-ups will be announced in {channel.mention}.")

    @levelconfig.command(name="message", usage="<text>", help="Level-up message. Variables: {user} {username} {server} {level}.", extras={"examples": ["!levelconfig message GG {user}, you hit level {level}!"]})
    @gate("mod_roles", "manage_guild")
    async def lc_message(self, ctx, *, text: str):
        if len(text) > 500:
            return await ctx.send(embed=utils.error("Max 500 characters."))
        await self._set(ctx, "level_message", text, "Level-up message updated.")

    @levelconfig.command(name="stack", usage="<on|off>", help="Keep all earned reward roles (on) or only the highest (off).")
    @gate("mod_roles", "manage_guild")
    async def lc_stack(self, ctx, state: bool):
        await self._set(ctx, "reward_stack", state, f"Reward roles will {'stack' if state else 'be replaced by the highest one'}.")

    @levelconfig.group(name="reward", invoke_without_command=True, usage="", help="Manage level role rewards.")
    @gate("mod_roles", "manage_guild")
    async def lc_reward(self, ctx):
        await ctx.send(embed=utils.command_usage_embed(ctx, ctx.command))

    @lc_reward.command(name="add", usage="<level> <role>", help="Give a role when members reach a level.", extras={"examples": ["!levelconfig reward add 10 @Regular"]})
    @gate("mod_roles", "manage_guild")
    async def reward_add(self, ctx, level: int, role: discord.Role):
        if not 1 <= level <= 500:
            return await ctx.send(embed=utils.error("Level must be between 1 and 500."))
        if role.managed or role.is_default() or role >= ctx.guild.me.top_role:
            return await ctx.send(embed=utils.error("I can't assign that role (managed, @everyone, or above my highest role)."))
        await self.bot.db.execute("INSERT INTO level_rewards (guild_id, level, role_id) VALUES (?, ?, ?) ON CONFLICT (guild_id, level) DO UPDATE SET role_id = excluded.role_id", (ctx.guild.id, level, role.id))
        await ctx.send(embed=utils.success(f"Members reaching level **{level}** will get {role.mention}."))

    @lc_reward.command(name="remove", usage="<level>", help="Remove the reward for a level.")
    @gate("mod_roles", "manage_guild")
    async def reward_remove(self, ctx, level: int):
        res = await self.bot.db.execute("DELETE FROM level_rewards WHERE guild_id = ? AND level = ?", (ctx.guild.id, level))
        await ctx.send(embed=utils.success("Reward removed.") if res.rowcount else utils.error("No reward at that level."))

    @lc_reward.command(name="list", help="List level rewards.")
    @gate("mod_roles", "manage_guild")
    async def reward_list(self, ctx):
        rows = await self.bot.db.fetchall("SELECT * FROM level_rewards WHERE guild_id = ? ORDER BY level", (ctx.guild.id,))
        await ctx.send(embed=discord.Embed(title="Level rewards", description="\n".join(f"Level **{r['level']}** → <@&{r['role_id']}>" for r in rows) or "None configured.", color=utils.BRAND))

    @levelconfig.command(name="setxp", usage="<user> <xp>", help="Set a member's total XP.", extras={"examples": ["!levelconfig setxp @User 5000"]})
    @gate("mod_roles", "manage_guild")
    async def lc_setxp(self, ctx, member: discord.Member, xp: int):
        if not 0 <= xp <= 100_000_000:
            return await ctx.send(embed=utils.error("XP must be between 0 and 100,000,000."))
        level = level_from_xp(xp)
        await self.bot.db.execute(
            "INSERT INTO levels (guild_id, user_id, xp, level) VALUES (?, ?, ?, ?) ON CONFLICT (guild_id, user_id) DO UPDATE SET xp = excluded.xp, level = excluded.level",
            (ctx.guild.id, member.id, xp, level))
        await self.apply_rewards(member, level)
        await ctx.send(embed=utils.success(f"**{member}** now has **{xp:,} XP** (level {level})."))

    @levelconfig.command(name="reset", usage="<user|all>", help="Reset one member's XP, or everyone's.", extras={"examples": ["!levelconfig reset @User", "!levelconfig reset all"]})
    @gate("mod_roles", "manage_guild")
    async def lc_reset(self, ctx, target: Union[discord.Member, discord.User, str]):
        if isinstance(target, str):
            if target.lower() != "all":
                return await ctx.send(embed=utils.error("Give a user, or `all`."))
            if not await ui.confirm(ctx, "Reset **everyone's** XP and levels? This can't be undone."):
                return
            await self.bot.db.execute("DELETE FROM levels WHERE guild_id = ?", (ctx.guild.id,))
            return await ctx.send(embed=utils.success("All XP has been reset."))
        await self.bot.db.execute("DELETE FROM levels WHERE guild_id = ? AND user_id = ?", (ctx.guild.id, target.id))
        await ctx.send(embed=utils.success(f"Reset XP for **{target}**."))


async def setup(bot):
    await bot.add_cog(Leveling(bot))
