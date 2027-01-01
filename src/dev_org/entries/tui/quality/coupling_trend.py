"""The Quality tab's Coupling trend view: how coupled the code is, per day on main (issue #3095).

Pure functions, no widget, drawn after the draft the owner approved on
22 December, ``docs/design/tui-demo/quality_draft.py``: a chart with one
column per day, over a small table that gives each count now, whether it moved
since the day before, and its value on the first day. The last line names the
files that still take the whole record store.
"""

from __future__ import annotations

from typing import Any

from rich.console import Group
from rich.table import Table
from rich.text import Text

from dev_org.entries.tui.quality.trend import NONE, TREND_DAYS, drawn, short, step

VIEW = "Coupling trend"
TITLE = "How coupled the code is, per day on main"
#: The table's rows, top to bottom: the label and the system measure it counts.
ROWS = (
    ("files taking the whole store", "whole_store"),
    ("clear stability breaks", "sdp_clear"),
    ("modules in the zone of pain", "zone_of_pain"),
    ("imports up the layers", "upward_imports"),
    ("modules in cycles", "modules_in_cycles"),
    ("modules", "modules"),
)
#: The chart's lines: the measure and the terminal's own colour (12 bright blue, 6 cyan, 1 red, 2 green).
#: The draft's code says yellow for the first, but its picture, which the owner approved, shows bright blue.
LINES = (("whole_store", 12), ("sdp_clear", 6), ("zone_of_pain", 1), ("upward_imports", 2))
#: The approved draft's help: each column and its meaning.
HELP = (
    ("now", "today's value on main"),
    ("last day", "↓ fell, ↑ rose, = unchanged since the day before"),
    ("first date", "the value on the first day the history covers"),
    (
        "whole store",
        "files outside the record store and the entries that take its whole contract (epic #2917)",
    ),
)
#: What '?' says about the view.
EXPLAIN = "\n".join(f"{name}: {meaning}" for name, meaning in HELP)
#: The empty line under the chart, the table's header and its rows.
TABLE_LINES = 2 + len(ROWS)
#: The lowest chart that still reads as one.
LEAST_CHART = 8


def _count(value: list[str] | int | None) -> int | None:
    """A measure as a number: the length of a list of names, or None on a day that did not measure it."""
    return len(value) if isinstance(value, list) else value


def days(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The last measure of each day, oldest first: the day and each row's count."""
    by_day: dict[str, dict[str, Any]] = {}
    for rec in history:
        day = str(rec.get("measured_at") or "")[:10]
        system = rec.get("system") or {}
        by_day[day] = {"day": day, **{key: _count(system.get(key)) for _, key in ROWS}}
    return [by_day[day] for day in sorted(by_day)]


def chart(points: list[dict[str, Any]], width: int, height: int) -> Text:
    """One line per measure over the days; a line starts on the first day that measured it."""
    if not points:
        return Text("No history kept yet: the chart starts with the first day measured on main.", style="dim")
    names = {key: label for label, key in ROWS}
    lines = tuple((names[key], colour, tuple(p[key] for p in points)) for key, colour in LINES)
    title = f"Coupling, last {len(points)} days on main, one commit per day (its last)"
    return drawn(title, tuple(short(p["day"]) for p in points), lines, (width, height)).copy()


def _number(value: int | None) -> str:
    return NONE if value is None else f"{value:,}"


def first_value(points: list[dict[str, Any]], key: str) -> str:
    """The value on the first day that measured ``key``; a later day than the column's is named."""
    found = next((p for p in points if p[key] is not None), None)
    if found is None:
        return NONE
    late = "" if found is points[0] else f" ({short(found['day'])})"
    return _number(found[key]) + late


def table(points: list[dict[str, Any]]) -> Table | Text:
    """Each count now, its move since the day before, and its value on the first day."""
    if len(points) < TREND_DAYS:
        return Text(" Only today's value is measured; there is no history yet.")
    prev, last = points[-2], points[-1]
    out = Table(box=None, padding=(0, 2, 0, 1), header_style="dim")
    out.add_column("")
    for header in ("now", "last day", short(points[0]["day"])):
        out.add_column(header, justify="right")
    for label, key in ROWS:
        first = Text(first_value(points, key), style="dim")
        out.add_row(label, _number(last[key]), step(prev[key], last[key]), first)
    return out


def rest(history: list[dict[str, Any]]) -> Text:
    """The line under the table: the files that still take the whole store on the last day."""
    left = history[-1].get("system", {}).get("whole_store") if history else None
    if left is None:
        return Text(" Which files take the whole store is not measured yet.", style="dim")
    names = ", ".join(left) or "none; only the entries do"
    return Text(f" Still taking the whole store: {names}", style="yellow" if left else "green")


def body(doc: dict[str, Any], width: int, room: int) -> Group:
    """The whole view in ``room`` lines: the chart takes what the table and the line under it leave.

    On a screen too low for both, the table stays and the chart goes: it holds the numbers.
    """
    history = doc.get("history") or []
    points, under = days(history), rest(history)
    under_lines = 1 + under.cell_len // width
    height = room - TABLE_LINES - under_lines
    if height < LEAST_CHART:
        return Group(table(points), under)
    return Group(chart(points, width, height), table(points), under)
