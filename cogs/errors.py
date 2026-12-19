import logging
import uuid

import discord
from discord.ext import commands

from core import utils

log = logging.getLogger(__name__)


def _perms(names):
    return ", ".join(n.replace("_", " ").title() for n in names)


class ErrorHandler(commands.Cog):
    category = None  # hidden from help

    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_command_error(self, ctx, error):
        if ctx.command is not None and hasattr(ctx.command, "on_error"):
            return
        if isinstance(error, commands.CommandInvokeError):
            error = error.original
        embed = self._embed_for(ctx, error)
        if embed is None:
            return
        try:
            await ctx.send(embed=embed, delete_after=30 if isinstance(error, commands.CommandOnCooldown) else None)
        except discord.HTTPException:
            pass

    def _embed_for(self, ctx, error):
        usage = lambda: utils.command_usage_embed(ctx, ctx.command)
        if isinstance(error, commands.CommandNotFound):
            return None
        if isinstance(error, commands.NoPrivateMessage):
            return utils.error("This command can only be used in a server.")
        if isinstance(error, commands.MissingPermissions):
            return utils.error(f"You need the **{_perms(error.missing_permissions)}** permission (or a configured staff role) to do that.")
        if isinstance(error, commands.BotMissingPermissions):
            return utils.error(f"I'm missing permissions: **{_perms(error.missing_permissions)}**. Please update my role.")
        if isinstance(error, commands.CommandOnCooldown):
            return utils.warning(f"Slow down! Try again in {error.retry_after:.1f}s.")
        if isinstance(error, utils.UserFacingError):
            return utils.error(str(error) or "That didn't work.")
        if isinstance(error, commands.MissingRequiredArgument):
            e = usage()
            e.description = f"❌ Missing required argument: `{error.param.name}`\n\n{e.description}"
            return e
        if isinstance(error, commands.BadUnionArgument):
            e = usage()
            e.description = f"❌ I couldn't understand `{error.param.name}`.\n\n{e.description}"
            return e
        if isinstance(error, (commands.BadArgument, commands.UserInputError)):
            e = usage()
            e.description = f"❌ {error}\n\n{e.description}"
            return e
        if isinstance(error, commands.CheckFailure):
            return utils.error("You can't use that command here.")
        if isinstance(error, discord.Forbidden):
            return utils.error("I don't have permission to do that. Check my role position and permissions.")
        if isinstance(error, discord.NotFound):
            return utils.error("That message, channel or user no longer exists.")
        if isinstance(error, discord.HTTPException):
            return utils.error(f"Discord rejected that request ({error.status}): {utils.truncate(error.text, 200)}")
        ref = uuid.uuid4().hex[:8]
        log.error("Unhandled error in command %s [ref %s]", ctx.command, ref, exc_info=error)
        return utils.error(f"An unexpected error occurred. Reference: `{ref}` (check the bot logs).")


async def setup(bot):
    await bot.add_cog(ErrorHandler(bot))
