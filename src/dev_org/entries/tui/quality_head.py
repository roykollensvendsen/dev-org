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
    "Sub-levels",
    "Responsibility",
    "Coverage",
    "Ratchet & trend",
    "Coupling trend",
)
#: The views that draw the history as a chart, so their title names its newest record.
CHART_VIEWS = ("Ratchet & trend", "Coupling trend")
TITLE = "Grades for the whole system and, under it, each layer, worst first"
#: The commit is named by its first characters, as the demo names it.
COMMIT_CHARS = 8
#: How many lines :func:`head` takes at any width: the one line of sub-views, then the title.
LINES = 2


#: The chosen view's colours, the active tab's in the demo.
CHOSEN = "bold #ddedf9 on #0178d4"
#: The mark at an edge the line was cut at, so a view out of sight is never silent.
CUT = "…"


def _line(chosen: str) -> tuple[Text, int]:
    """All the views with a blank on each side, as the demo's tabs, and where the chosen one ends."""
    line, end = Text(no_wrap=True, overflow="crop"), 0
    for name in VIEWS:
        line.append(f" {name} ", style=CHOSEN if name == chosen else "dim")
        if name == chosen:
            end = line.cell_len
    return line, end


def _scrolled(line: Text, end: int, width: int) -> Text:
    """``width`` columns of ``line`` that keep column ``end`` in sight, with a mark at each cut edge."""
    start = min(max(end + 1 - width, 0), line.cell_len - width)
    window = line[start : start + width]
    if start > 0:
        window = Text.assemble((CUT, "dim"), window[1:])
    if start + width < line.cell_len:
        window = Text.assemble(window[:-1], (CUT, "dim"))
    window.no_wrap, window.overflow = True, "crop"
    return window


def views(chosen: str = "Summary", width: int = 0) -> Text:
    """The sub-views on one line, spaced as in the demo, the chosen one marked blue (issue #3181).

    When ``width`` is narrower than the whole line, the line is scrolled just
    far enough to keep the chosen view in sight, never wrapped, and a cut edge
    shows a mark; a width of 0 means no limit.
    """
    line, end = _line(chosen)
    if width <= 0 or line.cell_len <= width:
        return line
    return _scrolled(line, end, width)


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


def charted(doc: dict[str, Any]) -> str:
    """'charted to <day.month hour.minute> at <commit>' of the history's newest record (issue #3748)."""
    history = doc.get("history") or []
    if not history:
        return "no history recorded"
    return measured(history[-1]).replace("measured", "charted to", 1) or "history undated"


def head(doc: dict[str, Any], chosen: str = "Summary", text: str = TITLE, width: int = 0) -> Text:
    """Both lines: the sub-views kept to ``width``, then the table's title and when it was measured.

    A chart draws the history, not the document, so its title names the newest
    record it draws: a chart that stopped moving shows its old day at a glance.
    """
    title = Text.assemble("\n ", (text, "bold"))
    when = charted(doc) if chosen in CHART_VIEWS and doc else measured(doc)
    if when:
        title.append(f"   {when}", style="dim")
    return Text.assemble(views(chosen, width), title)
