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
#: How many lines :func:`head` takes at any width: the one line of sub-views, then the title.
LINES = 2


def views(chosen: str = "Summary", width: int = 0) -> Text:
    """The sub-views on one line, the chosen one marked blue, each a blank either side as in the demo.

    When ``width`` is narrower than the whole line, the line is scrolled just
    far enough to keep the chosen view in sight, never wrapped (issue #3181);
    a width of 0 means no limit.
    """
    line, end = Text(no_wrap=True, overflow="crop"), 0
    for name in VIEWS:
        style = "bold #ddedf9 on #0178d4" if name == chosen else "dim"
        line.append(f" {name} ", style=style)
        if name == chosen:
            end = line.cell_len
    if width <= 0 or line.cell_len <= width:
        return line
    start = max(end - width, 0)
    return line[start : start + width]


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


def head(doc: dict[str, Any], chosen: str = "Summary", text: str = TITLE, width: int = 0) -> Text:
    """Both lines: the sub-views kept to ``width``, then the table's title and when it was measured."""
    title = Text.assemble("\n ", (text, "bold"))
    when = measured(doc)
    if when:
        title.append(f"   {when}", style="dim")
    return Text.assemble(views(chosen, width), title)
