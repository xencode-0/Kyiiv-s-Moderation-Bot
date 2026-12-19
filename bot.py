"""Community management bot entry point. Run with:  python bot.py"""
import asyncio
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

import discord
from discord.ext import commands
from dotenv import load_dotenv

from core.database import create_database
from core.modactions import ModActions
from core.settings import Settings

COGS = [
    "cogs.errors", "cogs.moderation", "cogs.logs", "cogs.automod", "cogs.embeds", "cogs.reactionroles",
    "cogs.giveaways", "cogs.polls", "cogs.suggestions", "cogs.announce", "cogs.info", "cogs.utility",
    "cogs.welcome", "cogs.leveling", "cogs.config", "cogs.help",  # help last: it inspects every command
]
log = logging.getLogger("bot")


async def prefix_callable(bot, message):
    prefix = bot.settings.get(message.guild.id, "prefix") if message.guild else "!"
    return commands.when_mentioned_or(prefix)(bot, message)


class CommunityBot(commands.Bot):
    def __init__(self, db):
        intents = discord.Intents.default()
        intents.members = True          # privileged: enable in the Developer Portal
        intents.message_content = True  # privileged: enable in the Developer Portal
        super().__init__(
            command_prefix=prefix_callable, intents=intents, help_command=None, case_insensitive=True,
            allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True, replied_user=False),
            activity=discord.Activity(type=discord.ActivityType.watching, name="!help"),
        )
        self.db = db
        self.settings = Settings(db)
        self.mod = ModActions(self)
        self.started_at = time.time()
        self._cooldown = commands.CooldownMapping.from_cooldown(8, 10.0, commands.BucketType.user)
        self.add_check(self._global_check)

    async def _global_check(self, ctx):
        if ctx.guild is None:
            raise commands.NoPrivateMessage()
        bucket = self._cooldown.get_bucket(ctx.message)
        retry = bucket.update_rate_limit() if bucket else None
        if retry:
            raise commands.CommandOnCooldown(bucket, retry, commands.BucketType.user)
        return True

    async def setup_hook(self):
        await self.db.connect()
        await self.settings.load()
        for ext in COGS:
            try:
                await self.load_extension(ext)
                log.info("Loaded %s", ext)
            except Exception:
                log.exception("Failed to load %s", ext)

    async def on_ready(self):
        log.info("Logged in as %s (%s) in %d servers", self.user, self.user.id, len(self.guilds))

    async def close(self):
        await super().close()
        await self.db.close()


def configure_logging():
    Path("logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-8s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)
    file = RotatingFileHandler("logs/bot.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    file.setFormatter(fmt)
    root.addHandler(file)
    logging.getLogger("discord.http").setLevel(logging.WARNING)


async def main():
    load_dotenv()
    configure_logging()
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token or token == "your-bot-token-here":
        print("DISCORD_TOKEN is missing. Copy .env.example to .env and paste your bot token into it.")
        sys.exit(1)
    try:
        db = create_database(os.getenv("DATABASE_URL"))
    except RuntimeError as exc:
        print(exc)
        sys.exit(1)
    bot = CommunityBot(db)
    try:
        async with bot:
            await bot.start(token)
    except discord.LoginFailure:
        print("Login failed: the token in .env is invalid. Reset it in the Developer Portal and try again.")
        sys.exit(1)
    except discord.PrivilegedIntentsRequired:
        print("Enable 'Server Members Intent' and 'Message Content Intent' in the Developer Portal (Bot tab), then restart.")
        sys.exit(1)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
