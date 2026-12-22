"""The two lines over the Quality tab's table: its sub-views, and when it was measured (issue #1668).

Drawn as the approved demo ``docs/design/tui-demo/quality_demo.py`` draws
them: the views side by side with the chosen one marked blue, and the
table's title followed by "measured <time> at <commit>" in Norway's time.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from rich.text import Text

OSLO = ZoneInfo("Europe/Oslo")
#: The demo's views, left to right; the tab draws the Summary.
VIEWS = (
    "Summary",
    "Hotspots",
    "Coupling hotspots",
    "Modules",
    "Complexity",
    "Layers & cycles",
    "Responsibility",
    "Coverage",
    "Ratchet & trend",
    "Coupling trend",
)
TITLE = "Grades for the whole system and, under it, each layer, worst first"
#: The commit is named by its first characters, as the demo names it.
COMMIT_CHARS = 8
#: The widest the line of sub-views runs before the next name starts a new line.
VIEWS_WIDTH = 120


def views(chosen: str = "Summary") -> Text:
    """The sub-views, the chosen one marked blue, as close as in the demo; a new line before 120 columns."""
    line, run = Text(), 0
    for name in VIEWS:
        style = "bold #ddedf9 on #0178d4" if name == chosen else "dim"
        if run + len(name) + 2 > VIEWS_WIDTH:
            line.append("\n")
            run = 0
        line.append(f" {name} ", style=style)
        run += len(name) + 2
    return line


def lines(width: int) -> int:
    """How many lines :func:`head` takes at ``width``: the sub-views, wrapped when narrow, and the title."""
    room = max(width, 1)
    return 1 + sum(1 + (max(len(row), 1) - 1) // room for row in views().plain.split("\n"))


def measured(doc: dict[str, Any]) -> str:
    """'measured <day.month hour.minute> at <commit>', or empty when the document names neither."""
    when, commit = doc.get("measured_at"), doc.get("commit")
    if not when or not commit:
        return ""
    try:
        moment = datetime.fromisoformat(str(when)).astimezone(OSLO)
    except ValueError:
        return f"measured at {str(commit)[:COMMIT_CHARS]}"
    return f"measured {moment:%d.%m %H.%M} at {str(commit)[:COMMIT_CHARS]}"


def head(doc: dict[str, Any], chosen: str = "Summary", text: str = TITLE) -> Text:
    """Both lines: the sub-views, then the table's title and when it was measured."""
    title = Text.assemble("\n ", (text, "bold"))
    when = measured(doc)
    if when:
        title.append(f"   {when}", style="dim")
    return Text.assemble(views(chosen), title)
