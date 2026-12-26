"""The Quality tab's Coupling trend view: how coupled the code is, per day on main (issue #3095, epic #1608).

Pure functions, no widget, drawn after the draft the owner approved on
22 December, ``docs/design/tui-demo/quality_draft.py``: a chart with one
column per day, over a small table that gives each count now, whether it moved
since the day before, and its value on the first day. The last line names the
files that still take the whole record store.

The coupling grade rests on the propagation cost, the average share of all
modules a change can reach (issue #4150). So above the counts the view draws
that cost per day on a scale of its own, since the much larger counts would
flatten it (issue #4471). A green line across marks the limit of the next
better grade, and the line under the chart says how far away it is.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

from rich.console import Group
from rich.table import Table
from rich.text import Text

from dev_org.core.quality import profile, propagation
from dev_org.core.quality.measure import grade
from dev_org.tui.quality.trend import NONE, TREND_DAYS, Line, Scale, drawn, short, step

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
COST = propagation.COST
#: The propagation cost's label in the table.
COST_LABEL = "propagation cost"
#: The terminal's own colours of the cost's line (5 magenta) and of the next better grade's limit (2 green).
COST_COLOUR, LIMIT_COLOUR = 5, 2
#: The document's field with the project's own grade limits for the propagation cost.
CUTS = "propagation_cuts"
#: The lines of a chart that hold no values: its title, its frame's two and its days.
FRAME_LINES = 4
#: The chart's lines: the measure and the terminal's own colour (12 bright blue, 6 cyan, 1 red, 2 green).
#: The draft's code says yellow for the first, but its picture, which the owner approved, shows bright blue.
LINES = (("whole_store", 12), ("sdp_clear", 6), ("zone_of_pain", 1), ("upward_imports", 2))
#: The approved draft's help: each column and its meaning.
HELP = (
    ("now", "today's value on main"),
    ("last day", "↓ fell, ↑ rose, = unchanged since the day before"),
    ("first date", "the value on the first day the history covers"),
    ("propagation cost", "the share of all modules a change can reach; the coupling grade rests on it"),
    ("green line", "over the counts: the limit of the next better coupling grade, from the quality profile"),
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
COST_CHART = 11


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


def cuts_of(checkout: Path | None) -> tuple[float, ...]:
    """The propagation cost's grade limits in the project's quality profile, A's first."""
    try:
        chosen = profile.load(checkout) if checkout else profile.CLEAN
    except OSError, ValueError:
        chosen = profile.CLEAN
    return chosen.cuts["propagation"]


def _scale(low: float, high: float, height: int) -> Scale:
    """A scale with one free row under ``low`` and over ``high``, so both marks lie on their own rows."""
    rows = height - FRAME_LINES
    free = (high - low) / (rows - 3) or 1.0
    return Scale(low - free, high + free, (low, high) if high > low else (low,))


def _latest(points: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The last day that measured the propagation cost."""
    return next((p for p in reversed(points) if p[COST] is not None), None)


def next_limit(cost: float, cuts: tuple[float, ...]) -> tuple[str, float] | None:
    """The next better grade than the one ``cost`` earns, and its limit; None at grade A."""
    at = "ABCDE".index(grade(cost, cuts))
    return ("ABCDE"[at - 1], cuts[at - 1]) if at else None


def cost_chart(points: list[dict[str, Any]], cuts: tuple[float, ...], width: int, height: int) -> Text:
    """The propagation cost per day on its own scale, and a line across at the next better grade's limit."""
    last = _latest(points)
    if last is None:
        return Text("")
    title = f"Propagation cost in percent, last {len(points)} days on main"
    costs = tuple(p[COST] for p in points)
    lines: list[Line] = [("", COST_COLOUR, costs)]
    known = [cost for cost in costs if cost is not None]
    ends = [min(known), max(known)]
    better = next_limit(last[COST], cuts)
    if better:
        letter, limit = better
        title += f"; green: {limit:.1f}, the limit for {letter}"
        lines.insert(0, ("", LIMIT_COLOUR, (limit,) * len(points)))
        ends.append(limit)
    labels = tuple(short(p["day"]) for p in points)
    out = drawn(title, labels, tuple(lines), (width, height), _scale(min(ends), max(ends), height)).copy()
    out.rstrip()  # the grade line follows at once
    return out


def chart(points: list[dict[str, Any]], width: int, height: int) -> Text:
    """One line per measure over the days; a line starts on the first day that measured it."""
    if not points:
        return Text("No history kept yet: the chart starts with the first day measured on main.", style="dim")
    names = {key: label for label, key in ROWS}
    lines = tuple((names[key], colour, tuple(p[key] for p in points)) for key, colour in LINES)
    title = f"Coupling, last {len(points)} days on main, one commit per day (its last)"
    return drawn(title, tuple(short(p["day"]) for p in points), lines, (width, height)).copy()


def grade_line(points: list[dict[str, Any]], cuts: tuple[float, ...]) -> Text:
    """The last measured propagation cost, its grade, and how far it is to the next better one."""
    last = _latest(points)
    if last is None:
        return Text(" The propagation cost is not measured yet.", style="dim")
    cost = last[COST]
    day = "" if last is points[-1] else f" on {short(last['day'])}"
    earned = grade(cost, cuts)
    given = propagation.capped(earned, (last["upward_imports"] or 0) + (last["modules_in_cycles"] or 0))
    said = f" {cost:.1f} %{day}, grade {given}"
    if given != earned:
        why = f"held there by imports up the layers or cycles; the cost alone gives {earned}"
        return Text(f"{said}, {why}", style="yellow")
    better = next_limit(cost, cuts)
    if better is None:
        return Text(f"{said}, the best", style="green")
    return Text(f"{said}, {_away(cost - better[1])} to {better[0]}", style="yellow" if given > "B" else "")


def _away(distance: float) -> str:
    """A distance in percent with one decimal, never a 0.0 that would say the limit is reached."""
    return f"{distance:.1f}" if round(distance, 1) else "under 0.1"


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
    out.add_row(COST_LABEL, _percent(last[COST]), step(prev[COST], last[COST]), first_cost)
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
    cuts = doc.get(CUTS) or cuts_of(None)
    points, under = days(history), rest(history)
    left = room - TABLE_LINES - (1 + under.cell_len // width) - 1  # the last one is the grade's line
    cost_lines, count_lines = _split(left, measured=_latest(points) is not None)
    parts: list[Any] = [cost_chart(points, cuts, width, cost_lines)] if cost_lines else []
    parts.append(grade_line(points, cuts))
    if count_lines:
        parts.append(chart(points, width, count_lines))
    return Group(*parts, table(points), under)


def _split(left: int, *, measured: bool) -> tuple[int, int]:
    """The lines the cost's chart and the counts' chart get of ``left``; 0 for one there is no room for."""
    if left < LEAST_CHART:
        return 0, 0
    if not measured:
        return 0, left
    if left < 2 * LEAST_CHART:
        return left, 0
    cost = min(COST_CHART, left - LEAST_CHART)
    return cost, left - cost
