"""Needs you rows that link to GitHub, and the question that releases a held pull request (issue #1440).

A row's number is a terminal hyperlink to its page, so a click opens it; ``a``
on a pull request held with ``needs:human`` asks before taking the label off.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.style import Style
from rich.text import Text
from textual.screen import ModalScreen
from textual.widgets import Static

from dev_org.service.journal.follow import needs

if TYPE_CHECKING:
    from textual import events
    from textual.app import ComposeResult


def what_cell(what: str, repo: str | None = None) -> Text:
    """The row's ``what`` in bold, its number linked to its GitHub page when it names one.

    Only the number carries the link: the cell's padding then stays plain
    spaces, which a screenshot keeps (issue #1440).
    """
    text = Text(what, style="bold")
    url = needs.page_url(what, repo)
    if url:
        start = what.index("#")
        end = what.find(" ", start)
        text.stylize(Style(link=url), start, len(what) if end < 0 else end)
    return text


def question(number: int) -> str:
    """What ``a`` asks before it releases pull request ``number``."""
    return f"Release #{number} for dev-org to merge? y/n"


class ReleaseDialog(ModalScreen[bool]):
    """Asks once; ``y`` answers yes, any other key leaves the pull request held."""

    DEFAULT_CSS = (
        "ReleaseDialog { align: center middle; } ReleaseDialog > Static { width: auto; padding: 1 2; }"
    )

    def __init__(self, number: int) -> None:
        """Ask about pull request ``number``."""
        super().__init__()
        self.number = number

    def compose(self) -> ComposeResult:
        """The question, alone in a box."""
        yield Static(question(self.number), id="release-question", classes="box")

    def on_key(self, event: events.Key) -> None:
        """Answer with the key: only ``y`` is a yes."""
        event.stop()
        event.prevent_default()
        self.dismiss(event.key == "y")
