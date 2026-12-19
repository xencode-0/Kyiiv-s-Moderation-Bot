"""Reusable UI building blocks: safe views/modals, paginator, confirmation prompts."""
import logging
from typing import List, Optional

import discord

from core import utils

log = logging.getLogger(__name__)


async def report_interaction_error(interaction: discord.Interaction, error: Exception) -> None:
    if isinstance(error, discord.Forbidden):
        text = "I don't have permission to do that. Please check my role and permissions."
    else:
        log.error("Unhandled interaction error", exc_info=error)
        text = "Something went wrong while handling that. Please try again."
    try:
        if interaction.response.is_done():
            await interaction.followup.send(embed=utils.error(text), ephemeral=True)
        else:
            await interaction.response.send_message(embed=utils.error(text), ephemeral=True)
    except discord.HTTPException:
        pass


async def dynamic_on_error(self, interaction: discord.Interaction, error: Exception) -> None:
    await report_interaction_error(interaction, error)


class SafeView(discord.ui.View):
    async def on_error(self, interaction, error, item):
        await report_interaction_error(interaction, error)


class SafeModal(discord.ui.Modal):
    async def on_error(self, interaction, error):
        await report_interaction_error(interaction, error)


class OwnedView(SafeView):
    """A view only its author can use; disables itself on timeout."""

    def __init__(self, author_id: int, *, timeout: float = 180):
        super().__init__(timeout=timeout)
        self.author_id = author_id
        self.message: Optional[discord.Message] = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(embed=utils.error("This menu belongs to someone else."), ephemeral=True)
            return False
        return True

    async def on_timeout(self) -> None:
        for child in self.children:
            child.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class Paginator(OwnedView):
    def __init__(self, author_id: int, pages: List[discord.Embed], *, timeout: float = 180):
        super().__init__(author_id, timeout=timeout)
        self.pages = pages
        self.index = 0
        self._sync()

    def _sync(self) -> None:
        self.prev.disabled = self.index <= 0
        self.next.disabled = self.index >= len(self.pages) - 1

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary)
    async def prev(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.index -= 1
        self._sync()
        await interaction.response.edit_message(embed=self.pages[self.index], view=self)

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.index += 1
        self._sync()
        await interaction.response.edit_message(embed=self.pages[self.index], view=self)


def paginate_lines(lines: List[str], *, title: str, color: int = utils.BRAND, per_page: int = 10, empty: str = "Nothing to show.") -> List[discord.Embed]:
    if not lines:
        return [discord.Embed(title=title, description=empty, color=color)]
    chunks = [lines[i:i + per_page] for i in range(0, len(lines), per_page)]
    pages = []
    for n, chunk in enumerate(chunks, 1):
        e = discord.Embed(title=title, description=utils.truncate("\n".join(chunk), 4000), color=color)
        e.set_footer(text=f"Page {n}/{len(chunks)} • {len(lines)} total")
        pages.append(e)
    return pages


async def send_pages(ctx, pages: List[discord.Embed]) -> None:
    if len(pages) == 1:
        await ctx.send(embed=pages[0])
        return
    view = Paginator(ctx.author.id, pages)
    view.message = await ctx.send(embed=pages[0], view=view)


class ConfirmView(OwnedView):
    def __init__(self, author_id: int, timeout: float = 30):
        super().__init__(author_id, timeout=timeout)
        self.value: Optional[bool] = None

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.danger)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.value = True
        await interaction.response.defer()
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.value = False
        await interaction.response.defer()
        self.stop()

    async def on_timeout(self) -> None:
        self.stop()


async def confirm(ctx, prompt: str, *, timeout: float = 30) -> bool:
    view = ConfirmView(ctx.author.id, timeout)
    msg = await ctx.send(embed=utils.warning(f"{prompt}\nThis expires in {int(timeout)} seconds."), view=view)
    await view.wait()
    try:
        await msg.delete()
    except discord.HTTPException:
        pass
    return bool(view.value)


class FieldsModal(SafeModal):
    """Generic modal. specs: list of dicts(key,label,style,required,max_length,placeholder,default)."""

    def __init__(self, title: str, specs: list, callback):
        super().__init__(title=title[:45])
        self._callback = callback
        self._inputs = {}
        for spec in specs:
            inp = discord.ui.TextInput(
                label=spec["label"][:45], style=spec.get("style", discord.TextStyle.short),
                required=spec.get("required", True), max_length=spec.get("max_length", 400),
                placeholder=spec.get("placeholder"), default=spec.get("default") or None,
            )
            self._inputs[spec["key"]] = inp
            self.add_item(inp)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self._callback(interaction, {k: v.value.strip() for k, v in self._inputs.items()})
