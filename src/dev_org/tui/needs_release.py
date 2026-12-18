"""Needs you rows that link to GitHub, and the question that releases a held pull request (issue #1440)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.style import Style
from rich.text import Text
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Static

from dev_org.follow import needs

if TYPE_CHECKING:
    from textual import events
    from textual.app import ComposeResult


def linked(what: str, repo: str | None) -> Text:
    """The row's ``what``, its number a terminal hyperlink (OSC 8) to its GitHub page."""
    url = needs.github_url(what, repo or "")
    if url is None:
        return Text(what, style="bold")
    found = needs.number_of(what)
    head, _, rest = what.partition(" ") if what.startswith("PR") else ("", "", what)
    text = Text(style="bold")
    if head:
        text.append(head + " ")
    number = f"#{found[1]}" if found else ""
    tail = rest.removeprefix(number)
    text.append(number, style=Style(link=url, underline=True))
    text.append(tail)
    return text


def held_number(what: str, why: str) -> int | None:
    """The pull request number of a row held with ``needs:human``, else None."""
    found = needs.number_of(what)
    if why != needs.HELD_WHY or found is None or found[0] != "pull":
        return None
    return found[1]


class ReleaseDialog(ModalScreen[bool]):
    """Asks once whether to release a held pull request; only ``y`` says yes."""

    def __init__(self, number: int) -> None:
        """Ask about pull request ``number``."""
        super().__init__()
        self.number = number

    def compose(self) -> ComposeResult:
        """The one question."""
        with Vertical(id="dlg"):
            yield Static(Text(f"Release #{self.number} for dev-org to merge? y/n", style="bold"))

    def on_key(self, event: events.Key) -> None:
        """Any key answers: ``y`` releases, every other key keeps the hold."""
        event.stop()
        self.dismiss(event.key == "y")
