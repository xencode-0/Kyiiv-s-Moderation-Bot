import logging
from typing import Dict, List, Optional

import discord
from discord.ext import commands

from core import ui, utils

log = logging.getLogger(__name__)
ORDER = ["Moderation", "Auto Moderation", "Logging", "Embeds", "Reaction Roles", "Giveaways", "Polls",
         "Suggestions", "Welcome", "Leveling", "Utility", "Configuration"]


def collect(bot) -> Dict[str, dict]:
    cats: Dict[str, dict] = {}
    for cog in bot.cogs.values():
        name = getattr(cog, "category", None)
        if not name:
            continue
        info = cats.setdefault(name, {"emoji": getattr(cog, "emoji", "📁"), "description": getattr(cog, "description", ""), "commands": []})
        info["commands"].extend(c for c in cog.get_commands() if not c.hidden)
    return {n: cats[n] for n in ORDER if n in cats} | {n: v for n, v in cats.items() if n not in ORDER}


def brief(command) -> str:
    return (command.help or "").strip().splitlines()[0] if command.help else ""


def category_embed(prefix: str, name: str, info: dict) -> discord.Embed:
    lines = []
    for cmd in sorted(info["commands"], key=lambda c: c.name):
        lines.append(f"`{prefix}{cmd.qualified_name}` — {brief(cmd)}")
        if isinstance(cmd, commands.Group):
            for sub in sorted(cmd.walk_commands(), key=lambda c: c.qualified_name):
                lines.append(f"　└ `{prefix}{sub.qualified_name}` — {utils.truncate(brief(sub), 70)}")
    e = discord.Embed(title=f"{info['emoji']} {name}", description=utils.truncate(f"*{info['description']}*\n\n" + "\n".join(lines), 4000), color=utils.BRAND)
    e.set_footer(text=f"{prefix}help <command> shows usage and examples")
    return e


def home_embed(bot, prefix: str, cats: Dict[str, dict]) -> discord.Embed:
    e = discord.Embed(title=f"{bot.user.name} • Help", description=f"Pick a category from the menu below, or use `{prefix}help <command>`.\nNeed to get started? Run `{prefix}setup`.", color=utils.BRAND)
    e.set_thumbnail(url=bot.user.display_avatar.url)
    for name, info in cats.items():
        count = sum(1 + (len(list(c.walk_commands())) if isinstance(c, commands.Group) else 0) for c in info["commands"])
        e.add_field(name=f"{info['emoji']} {name}", value=f"{info['description']}\n`{count}` commands", inline=True)
    return e


class HelpView(ui.OwnedView):
    def __init__(self, bot, author_id: int, prefix: str, cats: Dict[str, dict]):
        super().__init__(author_id, timeout=300)
        self.bot, self.prefix, self.cats = bot, prefix, cats
        self.select.options = [discord.SelectOption(label=n, value=n, emoji=i["emoji"], description=utils.truncate(i["description"], 100)) for n, i in cats.items()][:25]

    @discord.ui.select(placeholder="Browse a category…", row=0)
    async def select(self, interaction: discord.Interaction, select: discord.ui.Select):
        name = select.values[0]
        await interaction.response.edit_message(embed=category_embed(self.prefix, name, self.cats[name]), view=self)

    @discord.ui.button(label="Home", style=discord.ButtonStyle.secondary, emoji="🏠", row=1)
    async def home(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=home_embed(self.bot, self.prefix, self.cats), view=self)

    @discord.ui.button(label="Close", style=discord.ButtonStyle.danger, row=1)
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(view=None)


class Help(commands.Cog):
    category = None

    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="help", aliases=["commands", "h"], usage="[command or category]", help="Browse every command by category.", extras={"examples": ["!help", "!help ban", "!help moderation"]})
    async def help(self, ctx, *, query: Optional[str] = None):
        cats = collect(self.bot)
        prefix = ctx.clean_prefix
        if query:
            q = query.lower().strip().removeprefix(ctx.prefix or "\0")
            for name, info in cats.items():
                if q in (name.lower(), name.lower().replace(" ", "")):
                    return await ctx.send(embed=category_embed(prefix, name, info))
            cmd = self.bot.get_command(q)
            if cmd is None or cmd.hidden:
                return await ctx.send(embed=utils.error(f"No command or category named `{utils.truncate(query, 40)}`. Try `{prefix}help`."))
            return await ctx.send(embed=utils.command_usage_embed(ctx, cmd))
        view = HelpView(self.bot, ctx.author.id, prefix, cats)
        view.message = await ctx.send(embed=home_embed(self.bot, prefix, cats), view=view)


def _category_shortcut(name: str):
    async def callback(ctx):
        cats = collect(ctx.bot)
        await ctx.send(embed=category_embed(ctx.clean_prefix, name, cats[name]))
    return callback


async def setup(bot):
    await bot.add_cog(Help(bot))
    # `!moderation`, `!logging`, `!configuration`... open that category's help page (when the name is free).
    for name in collect(bot):
        alias = name.lower().replace(" ", "")
        if bot.get_command(alias) is None:
            bot.add_command(commands.Command(_category_shortcut(name), name=alias, help=f"Show all {name} commands.", hidden=True))
