"""Shared helpers: embeds, durations, flags, template rendering."""
import datetime as dt
import re
from typing import Dict, List, Optional, Tuple

import discord
from discord.ext import commands

BRAND, SUCCESS, ERROR, WARNING, INFO = 0x5865F2, 0x57F287, 0xED4245, 0xFEE75C, 0x3498DB


class UserFacingError(commands.CommandError):
    """Raise to show a clean message to the user."""


def utcnow() -> dt.datetime:
    return discord.utils.utcnow()


def now_ts() -> float:
    return utcnow().timestamp()


def from_ts(ts: float) -> dt.datetime:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc)


def success(text: str) -> discord.Embed:
    return discord.Embed(description=f"✅ {text}", color=SUCCESS)


def error(text: str) -> discord.Embed:
    return discord.Embed(description=f"❌ {text}", color=ERROR)


def warning(text: str) -> discord.Embed:
    return discord.Embed(description=f"⚠️ {text}", color=WARNING)


def info(text: str) -> discord.Embed:
    return discord.Embed(description=f"ℹ️ {text}", color=INFO)


def truncate(text, limit: int, suffix: str = "…") -> str:
    text = "" if text is None else str(text)
    return text if len(text) <= limit else text[: limit - len(suffix)] + suffix


def clean_reason(reason: Optional[str]) -> str:
    return truncate((reason or "").strip() or "No reason provided", 450)


# ---------------------------------------------------------------- durations
_UNITS = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}
_FULL = re.compile(r"(?:\d+[wdhms])+")
_PART = re.compile(r"(\d+)([wdhms])")
MAX_SECONDS = 365 * 86400


def parse_duration(text: str) -> dt.timedelta:
    cleaned = re.sub(r"\s+", "", str(text).lower())
    if not _FULL.fullmatch(cleaned):
        raise ValueError(f"Invalid duration `{truncate(text, 30)}`. Use formats like `30s`, `10m`, `2h`, `1d12h`, `1w`.")
    seconds = sum(int(n) * _UNITS[u] for n, u in _PART.findall(cleaned))
    if seconds <= 0:
        raise ValueError("Duration must be greater than zero.")
    if seconds > MAX_SECONDS:
        raise ValueError("Duration can't be longer than 365 days.")
    return dt.timedelta(seconds=seconds)


class Duration(commands.Converter):
    async def convert(self, ctx, argument: str) -> dt.timedelta:
        try:
            return parse_duration(argument)
        except ValueError as exc:
            raise commands.BadArgument(str(exc))


def format_duration(seconds: float) -> str:
    seconds = int(seconds)
    parts = []
    for name, size in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if seconds >= size:
            parts.append(f"{seconds // size}{name}")
            seconds %= size
    return " ".join(parts) or "0s"


# ------------------------------------------------------------ text helpers
def split_flags(text: str, names) -> Tuple[str, Dict[str, str]]:
    """Split 'prize words --role @a @b --channel #x' into ('prize words', {...})."""
    pattern = re.compile(r"(?:^|\s)--(" + "|".join(re.escape(n) for n in names) + r")(?=\s|$)", re.I)
    matches = list(pattern.finditer(text))
    if not matches:
        return text.strip(), {}
    head = text[: matches[0].start()].strip()
    flags = {}
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        flags[m.group(1).lower()] = text[m.end(): end].strip()
    return head, flags


async def parse_roles(ctx, text: str) -> List[discord.Role]:
    conv = commands.RoleConverter()
    return [await conv.convert(ctx, token) for token in text.split()]


def progress_bar(fraction: float, length: int = 12) -> str:
    fraction = max(0.0, min(1.0, fraction))
    filled = round(fraction * length)
    return "█" * filled + "░" * (length - filled)


def render_template(text: str, member: discord.abc.User, guild: discord.Guild) -> str:
    mapping = {
        "{user}": member.mention, "{username}": member.name, "{displayname}": member.display_name,
        "{userid}": str(member.id), "{server}": guild.name, "{membercount}": str(guild.member_count or len(guild.members)),
    }
    for key, value in mapping.items():
        text = text.replace(key, value)
    return text


def parse_color(text: str) -> int:
    names = {"red": 0xED4245, "green": 0x57F287, "blue": 0x3498DB, "blurple": 0x5865F2, "yellow": 0xFEE75C,
             "orange": 0xE67E22, "purple": 0x9B59B6, "pink": 0xEB459E, "black": 0x000001, "white": 0xFFFFFF,
             "gold": 0xF1C40F, "teal": 0x1ABC9C, "grey": 0x95A5A6, "gray": 0x95A5A6}
    t = text.strip().lower().lstrip("#")
    if t in names:
        return names[t]
    if t.startswith("0x"):
        t = t[2:]
    if re.fullmatch(r"[0-9a-f]{6}", t):
        return int(t, 16)
    raise ValueError("Invalid color. Use a hex code like `#5865F2` or a name like `red`.")


def is_url(text: str) -> bool:
    return bool(re.fullmatch(r"https?://[^\s]+", text.strip()))


def command_usage_embed(ctx, command: commands.Command) -> discord.Embed:
    prefix = ctx.clean_prefix
    usage = command.usage if command.usage is not None else command.signature
    e = discord.Embed(title=f"{prefix}{command.qualified_name}", description=command.help or "No description.", color=BRAND)
    e.add_field(name="Usage", value=f"`{prefix}{command.qualified_name} {usage}`".replace(" `", "`"), inline=False)
    examples = command.extras.get("examples")
    if examples:
        e.add_field(name="Examples", value="\n".join(f"`{x.replace('!', prefix, 1) if x.startswith('!') else x}`" for x in examples), inline=False)
    if command.aliases:
        e.add_field(name="Aliases", value=", ".join(f"`{prefix}{a}`" for a in command.aliases))
    if isinstance(command, commands.Group) and command.commands:
        lines = [f"`{prefix}{c.qualified_name} {c.usage if c.usage is not None else c.signature}`".replace(" `", "`") + f" — {(c.help or '').splitlines()[0] if c.help else ''}"
                 for c in sorted(command.commands, key=lambda c: c.name)]
        e.add_field(name="Subcommands", value=truncate("\n".join(lines), 1024), inline=False)
    return e
