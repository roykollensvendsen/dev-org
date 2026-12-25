"""The Quality tab's Coupling trend view: how coupled the code is, per day on main (issue #3095, epic #1608).

Pure functions, no widget, drawn after the draft the owner approved on
22 December, ``docs/design/tui-demo/quality_draft.py``: a chart with one
column per day, over a small table that gives each count now, whether it moved
since the day before, and its value on the first day. The last line names the
files that still take the whole record store.

The coupling grade rests on the propagation cost, the average share of all
modules a change can reach (issue #4150). So above the counts the view draws
the propagation cost per day on its own scale — the counts are so much larger
that they would flatten it — and a line that marks the limit of the next
better grade, read from the quality profile, and how far away it is.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

from rich.console import Group
from rich.table import Table
from rich.text import Text

from dev_org.core.quality.profile import CLEAN
from dev_org.tui.quality.trend import NONE, TREND_DAYS, drawn, short, step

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
#: The propagation cost's field in a system row, the number the coupling grade rests on (issue #4150).
COST = "propagation_cost"
#: The propagation cost's table row, a percent with one decimal, not a count.
COST_ROW = ("propagation cost", COST)
#: The propagation cost's chart line: its label and the terminal's own colour (5 magenta).
COST_LINE = "propagation cost"
COST_COLOUR = 5
#: The grade limits the propagation cost is graded against, read from the quality profile (epic #1608).
PROP_CUTS = CLEAN.cuts["propagation"]
#: The chart's lines: the measure and the terminal's own colour (12 bright blue, 6 cyan, 1 red, 2 green).
#: The draft's code says yellow for the first, but its picture, which the owner approved, shows bright blue.
LINES = (("whole_store", 12), ("sdp_clear", 6), ("zone_of_pain", 1), ("upward_imports", 2))
#: The approved draft's help: each column and its meaning.
HELP = (
    ("now", "today's value on main"),
    ("last day", "↓ fell, ↑ rose, = unchanged since the day before"),
    ("first date", "the value on the first day the history covers"),
    ("propagation cost", "the share of all modules a change can reach; the coupling grade rests on it"),
    ("grade", "the limit of the next better grade, read from the quality profile, and how far away it is"),
    (
        "whole store",
        "files outside the record store and the entries that take its whole contract (epic #2917)",
    ),
)
#: What '?' says about the view.
EXPLAIN = "\n".join(f"{name}: {meaning}" for name, meaning in HELP)
#: The empty line under the chart, the table's header, its count rows and the propagation cost row.
TABLE_LINES = 2 + len(ROWS) + 1
#: The lowest chart that still reads as one.
LEAST_CHART = 8
#: The propagation cost's own chart is kept small; the counts take the room left.
COST_CHART = 9


def _count(value: list[str] | int | None) -> int | None:
    """A measure as a number: the length of a list of names, or None on a day that did not measure it."""
    return len(value) if isinstance(value, list) else value


def days(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The last measure of each day, oldest first: the day, each row's count and the propagation cost."""
    by_day: dict[str, dict[str, Any]] = {}
    for rec in history:
        day = str(rec.get("day") or rec.get("measured_at") or "")[:10]
        system = rec.get("system") or rec
        by_day[day] = {
            "day": day,
            **{key: _count(system.get(key)) for _, key in ROWS},
            COST: system.get(COST),
        }
    return [by_day[day] for day in sorted(by_day)]


def cost_chart(points: list[dict[str, Any]], width: int, height: int) -> Text:
    """The propagation cost per day, on its own scale so the counts do not flatten it."""
    if not any(p[COST] is not None for p in points):
        return Text(
            " Propagation cost is not measured yet; the chart starts with the day it was.", style="dim"
        )
    labels = tuple(short(p["day"]) for p in points)
    line = ((COST_LINE, COST_COLOUR, tuple(p[COST] for p in points)),)
    title = f"Propagation cost, last {len(points)} days on main"
    return drawn(title, labels, line, (width, height)).copy()


def chart(points: list[dict[str, Any]], width: int, height: int) -> Text:
    """One line per measure over the days; a line starts on the first day that measured it."""
    if not points:
        return Text("No history kept yet: the chart starts with the first day measured on main.", style="dim")
    names = {key: label for label, key in ROWS}
    lines = tuple((names[key], colour, tuple(p[key] for p in points)) for key, colour in LINES)
    title = f"Coupling, last {len(points)} days on main, one commit per day (its last)"
    return drawn(title, tuple(short(p["day"]) for p in points), lines, (width, height)).copy()


def _letter(value: float) -> str:
    """The coupling letter of a propagation cost against the profile's cuts."""
    for letter, cut in zip("ABCD", PROP_CUTS, strict=True):
        if value <= cut:
            return letter
    return "E"


def grade_line(points: list[dict[str, Any]]) -> Text:
    """The propagation cost now, its grade, and the distance to the next better grade."""
    last = next((p for p in reversed(points) if p[COST] is not None), None)
    if last is None:
        return Text(" Propagation cost is not measured yet.", style="dim")
    value = last[COST]
    letter = _letter(value)
    if letter == "A":
        return Text(f" {value:.1f} %, grade A (best)", style="green")
    index = "ABCDE".index(letter)
    nxt = "ABCDE"[index - 1]
    limit = PROP_CUTS[index - 1]
    away = round(value - limit, 1)
    style = "bold red" if letter == "E" else "yellow" if letter in "CD" else ""
    return Text(f" {value:.1f} %, grade {letter}, {away:.1f} to {nxt}", style=style)


def _number(value: int | None) -> str:
    return NONE if value is None else f"{value:,}"


def _percent(value: float | None) -> str:
    return NONE if value is None else f"{value:.1f}%"


def first_value(points: list[dict[str, Any]], key: str, show: Callable[[Any], str] = _number) -> str:
    """The value on the first day that measured ``key``; a later day than the column's is named."""
    found = next((p for p in points if p[key] is not None), None)
    if found is None:
        return NONE
    late = "" if found is points[0] else f" ({short(found['day'])})"
    return show(found[key]) + late


def table(points: list[dict[str, Any]]) -> Table | Text:
    """Each count now, its move since the day before, its value on the first day, and the propagation cost."""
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
    first_cost = Text(first_value(points, COST, _percent), style="dim")
    out.add_row(COST_ROW[0], _percent(last[COST]), step(prev[COST], last[COST]), first_cost)
    return out


def rest(history: list[dict[str, Any]]) -> Text:
    """The line under the table: the files that still take the whole store on the last day."""
    left = history[-1].get("system", {}).get("whole_store") if history else None
    if left is None:
        return Text(" Which files take the whole store is not measured yet.", style="dim")
    names = ", ".join(left) or "none; only the entries do"
    return Text(f" Still taking the whole store: {names}", style="yellow" if left else "green")


def body(doc: dict[str, Any], width: int, room: int) -> Group:
    """The whole view in ``room`` lines: the propagation cost, its grade, the counts chart and the table.

    On a screen too low for both charts, the counts go and the propagation
    cost, the number the grade rests on, stays. Too low for that too, the
    table stays: it holds the numbers.
    """
    history = doc.get("history") or []
    points, under = days(history), rest(history)
    under_lines = 1 + under.cell_len // width
    grade = grade_line(points)
    chart_room = room - TABLE_LINES - under_lines - 1
    if chart_room < LEAST_CHART:
        return Group(table(points), grade, under)
    if chart_room < 2 * LEAST_CHART:
        return Group(cost_chart(points, width, chart_room), grade, table(points), under)
    cost_h = min(COST_CHART, chart_room - LEAST_CHART)
    return Group(
        cost_chart(points, width, cost_h),
        grade,
        chart(points, width, chart_room - cost_h),
        table(points),
        under,
    )
