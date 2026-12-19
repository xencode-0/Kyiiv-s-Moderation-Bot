"""Permission helpers. Staff = Discord permission OR a configured staff role."""
from discord.ext import commands


def has_role_in(bot, member, key: str) -> bool:
    ids = set(bot.settings.get(member.guild.id, key))
    return any(r.id in ids for r in member.roles)


def can_use(bot, member, key: str, perm: str) -> bool:
    p = member.guild_permissions
    return p.administrator or getattr(p, perm, False) or has_role_in(bot, member, key)


def is_staff(bot, member) -> bool:
    p = member.guild_permissions
    return p.administrator or p.manage_guild or p.manage_messages or has_role_in(bot, member, "mod_roles")


def gate(setting_key: str, perm: str):
    """Pass if the user has `perm`, is an administrator, or holds a role configured in `setting_key`."""
    async def predicate(ctx):
        if ctx.guild is None:
            raise commands.NoPrivateMessage()
        if can_use(ctx.bot, ctx.author, setting_key, perm):
            return True
        raise commands.MissingPermissions([perm])
    return commands.check(predicate)
