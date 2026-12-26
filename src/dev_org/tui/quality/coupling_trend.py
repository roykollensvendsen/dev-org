"""The Quality tab's Coupling trend view: how coupled the code is, per day on main (issue #3095).

Pure functions, no widget, drawn after the draft the owner approved on
22 December, ``docs/design/tui-demo/quality_draft.py``: a chart with one
column per day, over a small table that gives each count now, whether it moved
since the day before, and its value on the first day. The last line names the
files that still take the whole record store.

The coupling grade rests on the propagation cost (issue #4150), so the view
draws that too, on its own scale under the counts, with the limit of the next
better grade marked and a line saying how far away it is (part of epic #1608).
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

import plotext
from rich.console import Group
from rich.table import Table
from rich.text import Text

from dev_org.core.quality.profile import CLEAN
from dev_org.tui.quality.trend import NONE, TREND_DAYS, bare_spaces, drawn, short, step

VIEW = "Coupling trend"
TITLE = "How coupled the code is, per day on main"
#: The system measure the coupling grade rests on, in per cent (issue #4150).
COST = "propagation_cost"
#: The table's rows, top to bottom: the label and the system measure it counts.
ROWS = (
    ("files taking the whole store", "whole_store"),
    ("clear stability breaks", "sdp_clear"),
    ("modules in the zone of pain", "zone_of_pain"),
    ("imports up the layers", "upward_imports"),
    ("modules in cycles", "modules_in_cycles"),
    ("modules", "modules"),
    ("propagation cost %", COST),
)
#: How each row's value is written: counts with thousands, the cost with one decimal.
_FORMAT = {
    "whole_store": "{:,}",
    "sdp_clear": "{:,}",
    "zone_of_pain": "{:,}",
    "upward_imports": "{:,}",
    "modules_in_cycles": "{:,}",
    "modules": "{:,}",
    COST: "{:.1f}",
}
#: The chart's lines: the measure and the terminal's own colour (12 bright blue, 6 cyan, 1 red, 2 green).
#: The draft's code says yellow for the first, but its picture, which the owner approved, shows bright blue.
LINES = (("whole_store", 12), ("sdp_clear", 6), ("zone_of_pain", 1), ("upward_imports", 2))
#: The cost line's colour (5 magenta) and the next grade's limit (red).
COST_COLOUR = 5
LIMIT_COLOUR = "red"
#: The approved draft's help: each column and its meaning.
HELP = (
    ("now", "today's value on main"),
    ("last day", "↓ fell, ↑ rose, = unchanged since the day before"),
    ("first date", "the value on the first day the history covers"),
    (
        "whole store",
        "files outside the record store and the entries that take its whole contract (epic #2917)",
    ),
    ("propagation cost", "the system's coupling: the mean share of modules a change can reach, in per cent"),
    ("grade", "the cost's grade A to E, and the distance to the next better one"),
)
#: What '?' says about the view.
EXPLAIN = "\n".join(f"{name}: {meaning}" for name, meaning in HELP)
#: The empty line under the chart, the table's header and its rows.
TABLE_LINES = 2 + len(ROWS)
#: The lowest chart that still reads as one.
LEAST_CHART = 8
#: The lowest the propagation cost chart can be and still show its line and the grade's mark.
LEAST_COST = 6


def _count(value: list[str] | float | None) -> float | None:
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
    """One line per count over the days; a line starts on the first day that measured it."""
    if not points:
        return Text("No history kept yet: the chart starts with the first day measured on main.", style="dim")
    names = {key: label for label, key in ROWS}
    lines = tuple((names[key], colour, tuple(p[key] for p in points)) for key, colour in LINES)
    title = f"Coupling, last {len(points)} days on main, one commit per day (its last)"
    return drawn(title, tuple(short(p["day"]) for p in points), lines, (width, height)).copy()


def _grade_index(cost: float, cuts: tuple[float, ...]) -> int:
    """The index of ``cost``'s grade in the letters A..E: the first cut it passes, else E."""
    for i, cut in enumerate(cuts):
        if cost <= cut:
            return i
    return len(cuts)


def next_limit(points: list[dict[str, Any]]) -> float | None:
    """The cut the next better grade starts at, or None when the last day's grade is already A."""
    cost = points[-1][COST] if points else None
    if cost is None:
        return None
    index = _grade_index(cost, CLEAN.cuts["propagation"])
    if index == 0:
        return None
    return CLEAN.cuts["propagation"][index - 1]


def grade_line(points: list[dict[str, Any]]) -> Text:
    """The line under the cost chart: '8.8 %, grade D, 0.8 to C', read from the quality profile."""
    cost = points[-1][COST] if points else None
    if cost is None:
        return Text("Propagation cost is not measured yet.", style="dim")
    cuts = CLEAN.cuts["propagation"]
    index = _grade_index(cost, cuts)
    grade = "ABCDE"[index]
    if index == 0:
        return Text(f"{cost:.1f} %, grade A", style="green")
    return Text(f"{cost:.1f} %, grade {grade}, {cost - cuts[index - 1]:.1f} to {'ABCDE'[index - 1]}")


@lru_cache(maxsize=8)
def _cost_drawn(
    title: str,
    labels: tuple[str, ...],
    values: tuple[float | None, ...],
    limit: float | None,
    size: tuple[int, int],
) -> Text:
    """The cost chart, built once: its line on its own scale, and the next grade's limit in red.

    The counts are drawn on a far larger scale, so the cost gets a figure of its
    own; a day that did not measure it has no point, never a zero.
    """
    plotext.clear_figure()
    plotext.theme("clear")
    plotext.limitsize(width=False, height=False)
    plotext.plotsize(*size)
    known = {x: y for x, y in enumerate(values) if y is not None}
    top: float = 1
    if known:
        top = max(top, *known.values())
        plotext.plot(
            list(known), list(known.values()), marker="braille", label="propagation cost, %",
            color=COST_COLOUR,
        )
    if limit is not None:
        top = max(top, limit)
        plotext.hline(limit, LIMIT_COLOUR)
    plotext.xticks(list(range(len(labels))), list(labels))
    plotext.ylim(0, top * 1.15)
    plotext.title(title)
    return bare_spaces(Text.from_ansi(plotext.build()))


def cost_chart(points: list[dict[str, Any]], width: int, height: int) -> Text:
    """The propagation cost per day, on its own scale, with the next grade's limit marked."""
    if not points:
        return Text("No history kept yet: the chart starts with the first day measured on main.", style="dim")
    title = f"Propagation cost, last {len(points)} days on main (%)"
    values = tuple(p[COST] for p in points)
    labels = tuple(short(p["day"]) for p in points)
    return _cost_drawn(title, labels, values, next_limit(points), (width, height)).copy()


def _number(value: float | None, key: str) -> str:
    return NONE if value is None else _FORMAT[key].format(value)


def first_value(points: list[dict[str, Any]], key: str) -> str:
    """The value on the first day that measured ``key``; a later day than the column's is named."""
    found = next((p for p in points if p[key] is not None), None)
    if found is None:
        return NONE
    late = "" if found is points[0] else f" ({short(found['day'])})"
    return _number(found[key], key) + late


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
        out.add_row(label, _number(last[key], key), step(prev[key], last[key]), first)
    return out


def rest(history: list[dict[str, Any]]) -> Text:
    """The line under the table: the files that still take the whole store on the last day."""
    left = history[-1].get("system", {}).get("whole_store") if history else None
    if left is None:
        return Text(" Which files take the whole store is not measured yet.", style="dim")
    names = ", ".join(left) or "none; only the entries do"
    return Text(f" Still taking the whole store: {names}", style="yellow" if left else "green")


def body(doc: dict[str, Any], width: int, room: int) -> Group:
    """The whole view in ``room`` lines: the cost chart, the counts chart, the table and the line under.

    Each chart's title is drawn as a line of its own above its plot, so the two
    charts and their titles are reserved together. On a screen too low for both,
    the cost chart stays (it holds the grade) and the counts chart goes; on one
    too low for even that, the table stays and the charts go: they hold the numbers.
    """
    history = doc.get("history") or []
    points, under = days(history), rest(history)
    if not points:
        return Group(
            Text("No history kept yet: the chart starts with the first day measured on main.", style="dim"),
            table(points),
            under,
        )
    grade = grade_line(points)
    under_lines = 1 + under.cell_len // width
    grade_lines = 1 + grade.cell_len // width
    fixed = TABLE_LINES + under_lines + grade_lines
    # The space the two charts' plots share, after their titles are given back.
    plots = room - fixed - 2
    if plots >= LEAST_COST + LEAST_CHART:
        cost_h = min(max(LEAST_COST, plots * 2 // 5), plots - LEAST_CHART)
        return Group(
            cost_chart(points, width, cost_h),
            grade,
            chart(points, width, plots - cost_h),
            table(points),
            under,
        )
    if room - fixed - 1 >= LEAST_COST:
        return Group(cost_chart(points, width, room - fixed - 1), grade, table(points), under)
    return Group(table(points), under)
