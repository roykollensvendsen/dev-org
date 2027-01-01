"""The Quality tab's Ratchet & trend view: the measures per day on main (issues #1702, #2190).

Pure functions, no widget, drawn after the approved demo
``docs/design/tui-demo/quality_demo.py``: a line chart of the last days on
main, one commit per day, with three lines (functions with complexity over
10, switched-off complexity rules, functions over 80 lines). Under it a small
table gives each measure now, its change since the day before, and its value
on the first day. The line under the view says whether the ratchet held.
"""

from __future__ import annotations

import re
from functools import lru_cache
from itertools import pairwise
from typing import Any

import plotext
from rich.console import Group
from rich.style import Style
from rich.table import Table
from rich.text import Span, Text

from dev_org.entries.tui.stats_charts import CYAN, PURPLE, RED

#: A style that changes nothing on screen, set on every mark so a blank never shares a mark's style.
MARK = Style(bold=False)

VIEW = "Ratchet & trend"
TITLE = "Each measure per day on main; the ratchet holds switched-off rules down"
NONE = "\N{EN DASH}"
#: The fewest days that make a trend.
TREND_DAYS = 2
#: The chart's lines, as the demo shows them: measure, label and colour. The colours are RGB,
#: as in the Stats tab (issue #2166), because the app theme remaps named and numbered colours and
#: the demo draws the first line purple: what plotext calls yellow. A picture shows it so.
LINES = (
    ("over_10", "functions with CC > 10", PURPLE),
    ("noqa", "switched-off complexity rules", RED),
    ("functions_over_80", "functions over 80 lines", CYAN),
)
#: One line of a chart: its label, its colour (an RGB trio, or the terminal number a caller passes), and a
#: value per day, None where it was not measured.
type Line = tuple[str, int | tuple[int, int, int], tuple[float | None, ...]]
#: The small table's rows under the chart: label, measure and format.
MEASURES = (
    ("switched-off rules", "noqa", "{:,.0f}"),
    ("functions with CC > 10", "over_10", "{:,.0f}"),
    ("  share of all", "share", "{:.1f}%"),
    ("files over 800 lines", "files_over_800", "{:,.0f}"),
    ("lines", "lines", "{:,.0f}"),
)
#: What '?' says about the view.
EXPLAIN = (
    "Ratchet & trend: the last days on main, one commit per day (its last).\n"
    "The chart: functions with complexity over 10 (purple), complexity rules switched off by hand (red),\n"
    "and functions over 80 lines (cyan).\n"
    "now: today's value.  last day: ↓ fell, ↑ rose, = unchanged since the day before.\n"
    "The last column: the value on the first day of the history.\n"
    "ratchet: switched-off complexity rules may never rise; it holds while they do not."
)


def _profile(rec: dict[str, Any]) -> str:
    p = rec.get("profile")
    if isinstance(p, dict):
        return f"{p.get('name', '')} {p.get('version', '')}".strip()
    return str(p or "")


def _share(s: dict[str, Any]) -> float | None:
    if not s.get("functions") or s.get("over_10") is None:
        return None
    return 100 * float(s["over_10"]) / float(s["functions"])


def point(rec: dict[str, Any]) -> dict[str, Any]:
    """One history record as a day's measures, from a full record or the demo's flat one."""
    s = rec.get("system", rec)
    out = {key: s.get(key) for key in ("noqa", "over_10", "functions", "functions_over_80", "files_over_800")}
    out.update(
        day=str(rec.get("day") or rec.get("measured_at") or "")[:10],
        commit=str(rec.get("commit", ""))[:8],
        lines=s.get("lines"),
        coverage=s.get("coverage"),
        share=_share(s),
        profile=_profile(rec),
    )
    return out


def days(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The last measure of each day, oldest first."""
    by_day: dict[str, dict[str, Any]] = {}
    for rec in history:
        p = point(rec)
        by_day[p["day"]] = p
    return [by_day[d] for d in sorted(by_day)]


def short(day: str) -> str:
    """A day as the demo writes it: '20.12'."""
    return f"{day[8:10]}.{day[5:7]}"


def chart(doc: dict[str, Any], width: int, height: int) -> Text:
    """The demo's line chart of the history's days: three lines in the demo's colours."""
    points = days(doc.get("history") or [])
    if not points:
        return Text("No history kept yet: the chart starts with the first day measured on main.", style="dim")
    labels = tuple(short(p["day"]) for p in points)
    lines = tuple((label, colour, tuple(p[key] for p in points)) for key, label, colour in LINES)
    title = f"Last {len(labels)} days on main, one commit per day (its last)"
    return drawn(title, labels, lines, (width, height)).copy()


#: A labelled level line across a chart: its label, the value it stands at, and its colour.
type Level = tuple[str, float, int | tuple[int, int, int]]


def _draw_levels(levels: tuple[Level, ...], last: int) -> float:
    """Each level line, labelled (issue #5214); the highest level's value.

    A one-letter label, such as a grade, sits at the right edge; a longer one, such as
    the size floor's module count (issue #5301), at the left edge, where it has room.
    """
    for label, value, colour in levels:
        plotext.hline(value, colour)
        if len(label) == 1:
            plotext.text(label, x=last, y=value, color=colour)
        else:
            plotext.text(label, x=0, y=value, color=colour, alignment="left")
    return max((value for _, value, _ in levels), default=1)


@lru_cache(maxsize=8)
def drawn(
    title: str,
    labels: tuple[str, ...],
    lines: tuple[Line, ...],
    size: tuple[int, int],
    levels: tuple[Level, ...] = (),
) -> Text:
    """The chart of these days' lines at this size, built once; a day without a value has no point.

    Building it took most of the key that opens the view, up to 0.09 s on a busy
    machine against TUI-17's 0.1 s; the chart only changes with the history or the size.
    A level line, such as a grade cut, is drawn across the whole chart under the lines.
    """
    plotext.clear_figure()
    plotext.theme("clear")
    # The tab knows its size; plotext would cut it to the terminal it finds.
    plotext.limitsize(width=False, height=False)
    plotext.plotsize(*size)
    top: float = _draw_levels(levels, len(labels) - 1)
    for label, colour, values in lines:
        known = {x: y for x, y in enumerate(values) if y is not None}
        if known:
            top = max(top, *known.values())
            plotext.plot(list(known), list(known.values()), marker="braille", label=label, color=colour)
    plotext.xticks(list(range(len(labels))), list(labels))
    plotext.ylim(0, top * 1.15)
    plotext.title(title)
    return bare_spaces(Text.from_ansi(plotext.build()))


def bare_spaces(text: Text) -> Text:
    """The chart with its blank cells unstyled, as the approved demo draws them (issue #3095).

    plotext colours its blanks like the frame, so a picture of the screen wrote a run of blanks
    and the frame's '│' as one piece of text, and a viewer that sets text in its own widths drew
    that '│' inside the chart, beside the lines. Unstyled blanks keep every mark on its own cell;
    a single blank between words keeps its style, so a title still reads as words.
    """
    out = text.blank_copy(text.plain)
    blanks = [match.span() for match in re.finditer(r"\s{2,}", text.plain)]
    # A mark plotext leaves unstyled still differs from a blank, so the two never join.
    for span in [Span(0, len(text.plain), MARK), *text.spans]:
        start = span.start
        for low, high in [*blanks, (span.end, span.end)]:
            if low >= start:
                out.stylize(span.style, start, min(low, span.end))
            start = max(start, high)
    return out


def step(before: float | None, now: float | None) -> Text:
    """The change since the day before: ↓ fell (green), ↑ rose (red), = held; a dash with nothing."""
    if before is None or now is None:
        return Text(NONE, style="dim")
    if now > before:
        return Text("↑", style="red")
    if now < before:
        return Text("↓", style="green")
    return Text("=", style="dim")


def _fmt(value: float | None, fmt: str) -> str:
    return NONE if value is None else fmt.format(value)


def table(doc: dict[str, Any]) -> Table | Text:
    """The demo's small table under the chart: each measure now, since the last day, and on the first day."""
    points = days(doc.get("history") or [])
    if len(points) < TREND_DAYS:
        return Text(" Only today's value is measured; there is no history yet.", style="dim")
    first, prev, last = points[0], points[-2], points[-1]
    out = Table(box=None, padding=(0, 2, 0, 1), header_style="dim")
    out.add_column("")
    out.add_column("now", justify="right")
    out.add_column("last day", justify="right")
    out.add_column(short(first["day"]), justify="right")
    for label, key, fmt in MEASURES:
        out.add_row(
            label,
            _fmt(last[key], fmt),
            step(prev[key], last[key]),
            Text(_fmt(first[key], fmt), style="dim"),
        )
    return out


def body(doc: dict[str, Any], width: int, height: int) -> Group:
    """The whole view: the chart over the small table; the ratchet line sits under the view."""
    return Group(chart(doc, width, height), table(doc))


def changes(doc: dict[str, Any]) -> list[str]:
    """The days the quality profile changed on."""
    points = days(doc.get("history") or [])
    return [b["day"] for a, b in pairwise(points) if a["profile"] != b["profile"]]


def ratchet(doc: dict[str, Any]) -> Text:
    """The line under the view: whether switched-off rules rose on the last day, and since when they held."""
    points = [p for p in days(doc.get("history") or []) if p["noqa"] is not None]
    if len(points) < TREND_DAYS:
        return Text("Only one day is measured; there is no trend yet.", style="dim")
    last = points[-1]
    if last["noqa"] > points[-2]["noqa"]:
        return Text(f"Ratchet broken: switched-off rules rose on {last['day']}", style="bold red")
    since = len(points) - 1
    while since > 0 and points[since]["noqa"] <= points[since - 1]["noqa"]:
        since -= 1
    first = points[since]
    held = f"since {first['day']} ({first['noqa']} → {last['noqa']})"
    return Text(f"Ratchet held: switched-off rules have not risen {held}", style="green")
