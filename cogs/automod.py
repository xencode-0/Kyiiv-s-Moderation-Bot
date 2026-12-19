import collections
import logging
import re
import time
from typing import Optional, Union

import discord
from discord.ext import commands, tasks

from core import ui, utils
from core.checks import gate
from core.settings import RULE_DEFAULTS

log = logging.getLogger(__name__)
ACTIONS = ("delete", "warn", "timeout", "mute", "kick", "ban")
INVITE_RE = re.compile(r"(?:discord(?:app)?\.(?:gg|com/invite)|discord\.me|invite\.gg)/[\w-]+", re.I)
URL_RE = re.compile(r"(?:https?://|www\.)([^\s/<>]+)", re.I)
RULE_INFO = {
    "spam": "Too many messages in a short time",
    "flood": "Excessive caps, repeated characters or line spam",
    "duplicate": "Repeating the same message",
    "mentions": "Too many user/role mentions in one message",
    "words": "Blocked words list",
    "links": "Any link (except whitelisted domains)",
    "invites": "Discord invite links",
}
THRESHOLD_KEYS = {  # name -> (rule, key, min, max)
    "spam_count": ("spam", "count", 2, 30), "spam_seconds": ("spam", "seconds", 1, 60),
    "duplicate_count": ("duplicate", "count", 2, 20), "duplicate_seconds": ("duplicate", "seconds", 5, 600),
    "mentions_max": ("mentions", "max", 2, 50), "caps_percent": ("flood", "caps_percent", 30, 100),
    "caps_min_length": ("flood", "min_length", 5, 200), "max_repeat": ("flood", "max_repeat", 5, 100),
    "max_lines": ("flood", "max_lines", 3, 50),
}


class AutoMod(commands.Cog):
    category = "Auto Moderation"
    emoji = "🤖"
    description = "Anti-spam, anti-flood, duplicate, mention, word, link and invite filters."

    def __init__(self, bot):
        self.bot = bot
        self.history = collections.defaultdict(lambda: collections.deque(maxlen=60))  # (guild,user) -> (ts, content)
        self.words_cache = {}

    async def cog_load(self):
        self.cleanup.start()

    async def cog_unload(self):
        self.cleanup.cancel()

    @tasks.loop(minutes=10)
    async def cleanup(self):
        cutoff = time.time() - 700
        for key in [k for k, v in self.history.items() if not v or v[-1][0] < cutoff]:
            self.history.pop(key, None)

    # ------------------------------------------------------------- detection
    async def _words(self, guild_id: int):
        if guild_id not in self.words_cache:
            rows = await self.bot.db.fetchall("SELECT word FROM blocked_words WHERE guild_id = ?", (guild_id,))
            words = [r["word"] for r in rows]
            pattern = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(w) for w in words) + r")(?!\w)", re.I) if words else None
            self.words_cache[guild_id] = pattern
        return self.words_cache[guild_id]

    def _violation(self, message, rules) -> Optional[tuple]:
        """Return (rule_name, reason) for the first rule broken, else None."""
        content = message.content or ""
        now = time.time()
        key = (message.guild.id, message.author.id)
        hist = self.history[key]
        hist.append((now, content.lower().strip()))

        r = rules["spam"]
        if r["enabled"] and sum(1 for t, _ in hist if now - t <= r["seconds"]) >= r["count"]:
            hist.clear()
            return "spam", f"Spamming ({r['count']} messages in {r['seconds']}s)"
        r = rules["duplicate"]
        if r["enabled"] and content.strip():
            same = sum(1 for t, c in hist if now - t <= r["seconds"] and c == content.lower().strip())
            if same >= r["count"]:
                return "duplicate", "Sending duplicate messages"
        r = rules["mentions"]
        if r["enabled"] and len(set(m.id for m in message.mentions) | set(m.id for m in message.role_mentions)) + (1 if message.mention_everyone else 0) > r["max"]:
            return "mentions", f"Too many mentions (max {r['max']})"
        r = rules["flood"]
        if r["enabled"]:
            letters = [c for c in content if c.isalpha()]
            if len(letters) >= r["min_length"] and sum(c.isupper() for c in letters) * 100 / len(letters) >= r["caps_percent"]:
                return "flood", "Excessive capital letters"
            if re.search(r"(.)\1{%d,}" % r["max_repeat"], content, re.S):
                return "flood", "Excessive repeated characters"
            if content.count("\n") >= r["max_lines"]:
                return "flood", "Too many line breaks"
        r = rules["invites"]
        if r["enabled"] and INVITE_RE.search(content):
            return "invites", "Posting invite links"
        r = rules["links"]
        if r["enabled"]:
            allowed = [d.lower() for d in r["whitelist"]]
            for host in URL_RE.findall(content):
                host = host.lower().split(":")[0]
                if not any(host == d or host.endswith("." + d) for d in allowed):
                    return "links", "Posting links"
        return None

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author.bot or not message.guild or not isinstance(message.author, discord.Member):
            return
        s = self.bot.settings
        gid = message.guild.id
        if not s.get(gid, "automod_enabled"):
            return
        member = message.author
        if member.guild_permissions.administrator or member.guild_permissions.manage_messages:
            return
        if message.channel.id in s.get(gid, "automod_exempt_channels") or any(r.id in s.get(gid, "automod_exempt_roles") for r in member.roles):
            return
        rules = {name: s.rule(gid, name) for name in RULE_DEFAULTS}
        hit = self._violation(message, rules)
        if hit is None and rules["words"]["enabled"]:
            pattern = await self._words(gid)
            if pattern and pattern.search(message.content or ""):
                hit = ("words", "Using a blocked word")
        if hit is None:
            return
        rule_name, reason = hit
        rule = rules[rule_name]
        try:
            await message.delete()
        except discord.HTTPException:
            pass
        action = rule["action"]
        full_reason = f"AutoMod ({rule_name}): {reason}"
        notice = f"{member.mention}, your message was removed: **{reason}**."
        if action != "delete":
            case = await self.bot.mod.apply_punishment(message.guild, member, action, rule.get("duration"), full_reason)
            if case:
                notice += f" Action taken: **{action}**."
        try:
            await message.channel.send(embed=utils.warning(notice), delete_after=6)
        except discord.HTTPException:
            pass
        if action == "delete":  # no case was created, so log it ourselves
            logs = self.bot.get_cog("Logging")
            if logs:
                e = discord.Embed(title="🤖 AutoMod deleted a message", description=utils.truncate(message.content, 1000) or "*empty*", color=utils.WARNING)
                e.add_field(name="User", value=member.mention)
                e.add_field(name="Rule", value=rule_name)
                e.add_field(name="Channel", value=message.channel.mention)
                await logs.send(message.guild, "moderation", e)

    # -------------------------------------------------------------- commands
    @commands.group(name="automod", invoke_without_command=True, usage="", help="Show the auto moderation configuration.", extras={"examples": ["!automod"]})
    @gate("mod_roles", "manage_guild")
    async def automod(self, ctx):
        s, gid = self.bot.settings, ctx.guild.id
        e = discord.Embed(title="🤖 Auto moderation", description=f"Status: **{'ON' if s.get(gid, 'automod_enabled') else 'OFF'}**\nStaff with Manage Messages are always exempt.", color=utils.BRAND)
        for name, desc in RULE_INFO.items():
            r = s.rule(gid, name)
            extra = ", ".join(f"{k}={v}" for k, v in r.items() if k not in ("enabled", "action", "duration", "whitelist"))
            if name == "links" and r["whitelist"]:
                extra = f"whitelist: {', '.join(r['whitelist'])}"
            dur = f" ({r['duration']})" if r["action"] in ("timeout", "mute") else ""
            e.add_field(name=f"{'🟢' if r['enabled'] else '🔴'} {name}", value=f"{desc}\nAction: `{r['action']}{dur}`" + (f"\n{extra}" if extra else ""), inline=False)
        roles, chans = s.get(gid, "automod_exempt_roles"), s.get(gid, "automod_exempt_channels")
        e.add_field(name="Exempt", value=f"Roles: {' '.join(f'<@&{r}>' for r in roles) or 'none'}\nChannels: {' '.join(f'<#{c}>' for c in chans) or 'none'}", inline=False)
        p = ctx.clean_prefix
        e.set_footer(text=f"{p}automod on/off • toggle <rule> • action <rule> <action> [duration] • set <name> <value> • words • exempt • whitelist")
        await ctx.send(embed=e)

    @automod.command(name="on", help="Enable auto moderation for this server.")
    @gate("mod_roles", "manage_guild")
    async def am_on(self, ctx):
        await self.bot.settings.set(ctx.guild.id, "automod_enabled", True)
        self.bot.dispatch("config_change", ctx.guild, ctx.author, "AutoMod was **enabled**")
        await ctx.send(embed=utils.success("Auto moderation is now **enabled**."))

    @automod.command(name="off", help="Disable auto moderation for this server.")
    @gate("mod_roles", "manage_guild")
    async def am_off(self, ctx):
        await self.bot.settings.set(ctx.guild.id, "automod_enabled", False)
        self.bot.dispatch("config_change", ctx.guild, ctx.author, "AutoMod was **disabled**")
        await ctx.send(embed=utils.success("Auto moderation is now **disabled**."))

    @automod.command(name="toggle", usage="<rule>", help=f"Enable/disable one rule ({', '.join(RULE_INFO)}).", extras={"examples": ["!automod toggle links"]})
    @gate("mod_roles", "manage_guild")
    async def am_toggle(self, ctx, rule: str):
        rule = rule.lower()
        if rule not in RULE_INFO:
            return await ctx.send(embed=utils.error(f"Unknown rule. Choose from: {', '.join(f'`{r}`' for r in RULE_INFO)}"))
        new = not self.bot.settings.rule(ctx.guild.id, rule)["enabled"]
        await self.bot.settings.set_rule(ctx.guild.id, rule, enabled=new)
        await ctx.send(embed=utils.success(f"Rule **{rule}** is now **{'enabled' if new else 'disabled'}**."))

    @automod.command(name="action", usage="<rule> <action> [duration]", help=f"Set the punishment for a rule. Actions: {', '.join(ACTIONS)}.", extras={"examples": ["!automod action spam timeout 10m", "!automod action invites delete"]})
    @gate("mod_roles", "manage_guild")
    async def am_action(self, ctx, rule: str, action: str, duration: Optional[utils.Duration] = None):
        rule, action = rule.lower(), action.lower()
        if rule not in RULE_INFO or action not in ACTIONS:
            return await ctx.send(embed=utils.error(f"Rules: {', '.join(RULE_INFO)}\nActions: {', '.join(ACTIONS)}"))
        values = {"action": action}
        if duration:
            values["duration"] = utils.format_duration(duration.total_seconds()).replace(" ", "")
        await self.bot.settings.set_rule(ctx.guild.id, rule, **values)
        await ctx.send(embed=utils.success(f"Rule **{rule}** will now use **{action}**" + (f" for {values['duration']}." if duration else ".")))

    @automod.command(name="set", usage="<name> <value>", help="Tune a threshold: " + ", ".join(THRESHOLD_KEYS), extras={"examples": ["!automod set spam_count 5", "!automod set mentions_max 4"]})
    @gate("mod_roles", "manage_guild")
    async def am_set(self, ctx, name: str, value: int):
        name = name.lower()
        if name not in THRESHOLD_KEYS:
            return await ctx.send(embed=utils.error("Unknown setting. Options: " + ", ".join(f"`{k}`" for k in THRESHOLD_KEYS)))
        rule, key, lo, hi = THRESHOLD_KEYS[name]
        if not lo <= value <= hi:
            return await ctx.send(embed=utils.error(f"`{name}` must be between {lo} and {hi}."))
        await self.bot.settings.set_rule(ctx.guild.id, rule, **{key: value})
        await ctx.send(embed=utils.success(f"`{name}` set to **{value}**."))

    @automod.group(name="words", invoke_without_command=True, usage="", help="Manage blocked words (add/remove/list).")
    @gate("mod_roles", "manage_guild")
    async def am_words(self, ctx):
        await ctx.send(embed=utils.command_usage_embed(ctx, ctx.command))

    @am_words.command(name="add", usage="<word or phrase>", help="Block a word or phrase.", extras={"examples": ["!automod words add badword"]})
    @gate("mod_roles", "manage_guild")
    async def words_add(self, ctx, *, word: str):
        word = word.lower().strip()
        if len(word) < 2 or len(word) > 60:
            return await ctx.send(embed=utils.error("Words must be 2-60 characters."))
        await self.bot.db.execute("INSERT INTO blocked_words (guild_id, word) VALUES (?, ?) ON CONFLICT (guild_id, word) DO NOTHING", (ctx.guild.id, word))
        self.words_cache.pop(ctx.guild.id, None)
        try:
            await ctx.message.delete()  # don't leave the word visible
        except discord.HTTPException:
            pass
        await ctx.send(embed=utils.success("Word added to the blocklist."), delete_after=8)

    @am_words.command(name="remove", usage="<word>", help="Remove a blocked word.")
    @gate("mod_roles", "manage_guild")
    async def words_remove(self, ctx, *, word: str):
        res = await self.bot.db.execute("DELETE FROM blocked_words WHERE guild_id = ? AND word = ?", (ctx.guild.id, word.lower().strip()))
        self.words_cache.pop(ctx.guild.id, None)
        await ctx.send(embed=utils.success("Word removed.") if res.rowcount else utils.error("That word isn't blocked."))

    @am_words.command(name="list", help="Show blocked words (sent privately).")
    @gate("mod_roles", "manage_guild")
    async def words_list(self, ctx):
        rows = await self.bot.db.fetchall("SELECT word FROM blocked_words WHERE guild_id = ? ORDER BY word", (ctx.guild.id,))
        if not rows:
            return await ctx.send(embed=utils.info("No blocked words configured."))
        try:
            await ctx.author.send(embed=discord.Embed(title=f"Blocked words in {ctx.guild.name}", description=utils.truncate(", ".join(f"||{r['word']}||" for r in rows), 4000), color=utils.BRAND))
            await ctx.send(embed=utils.success("I sent you the list in DMs."))
        except discord.Forbidden:
            await ctx.send(embed=utils.error("I couldn't DM you. Enable DMs from server members."))

    @automod.command(name="exempt", usage="<role|channel>", help="Toggle a role or channel as exempt from auto moderation.", extras={"examples": ["!automod exempt @Trusted", "!automod exempt #memes"]})
    @gate("mod_roles", "manage_guild")
    async def am_exempt(self, ctx, target: Union[discord.Role, discord.TextChannel]):
        key = "automod_exempt_roles" if isinstance(target, discord.Role) else "automod_exempt_channels"
        added = await self.bot.settings.toggle_in_list(ctx.guild.id, key, target.id)
        await ctx.send(embed=utils.success(f"{target.mention} is {'now exempt' if added else 'no longer exempt'}."))

    @automod.command(name="whitelist", usage="<domain>", help="Toggle a domain that the link filter allows.", extras={"examples": ["!automod whitelist youtube.com"]})
    @gate("mod_roles", "manage_guild")
    async def am_whitelist(self, ctx, domain: str):
        domain = re.sub(r"^https?://", "", domain.lower()).strip("/")
        if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", domain):
            return await ctx.send(embed=utils.error("Enter a domain like `youtube.com`."))
        wl = self.bot.settings.rule(ctx.guild.id, "links")["whitelist"]
        added = domain not in wl
        wl = wl + [domain] if added else [d for d in wl if d != domain]
        await self.bot.settings.set_rule(ctx.guild.id, "links", whitelist=wl)
        await ctx.send(embed=utils.success(f"`{domain}` is {'now allowed' if added else 'no longer allowed'} by the link filter."))


async def setup(bot):
    await bot.add_cog(AutoMod(bot))
