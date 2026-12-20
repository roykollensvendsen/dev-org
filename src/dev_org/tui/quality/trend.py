"""The Quality tab's Ratchet & trend view: the measures per day on main (issues #1702, #2190).

Pure functions, no widget, drawn after the approved demo
``docs/design/tui-demo/quality_demo.py``: a line chart of the last days on
main, one commit per day, with three lines (functions with complexity over
10, switched-off complexity rules, functions over 80 lines). Under it a small
table gives each measure now, its change since the day before, and its value
on the first day. The line under the view says whether the ratchet held.
"""

from __future__ import annotations

from itertools import pairwise
from typing import Any

import plotext
from rich.console import Group
from rich.table import Table
from rich.text import Text

from dev_org.tui.stats_charts import CYAN, PURPLE, RED

VIEW = "Ratchet & trend"
TITLE = "Each measure per day on main; the ratchet holds switched-off rules down"
NONE = "\N{EN DASH}"
#: The fewest days that make a trend.
TREND_DAYS = 2
#: The chart's lines, as the demo shows them: measure, label and colour. The colours are RGB,
#: as in the Stats tab (issue #2166): the app theme remaps named and numbered colours.
LINES = (
    ("over_10", "functions with CC > 10", PURPLE),
    ("noqa", "switched-off complexity rules", RED),
    ("functions_over_80", "functions over 80 lines", CYAN),
)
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


#: The last chart drawn: its document, size and text. A full-width chart takes plotext near
#: 30 ms, so the tab draws it once when the document arrives and the key that shows it reuses it.
_DRAWN: dict[str, Any] = {}


def chart(doc: dict[str, Any], width: int, height: int) -> Text:
    """The demo's line chart of the history's days, drawn once per document and size."""
    if _DRAWN.get("doc") is not doc or _DRAWN.get("size") != (width, height):
        _DRAWN.update(doc=doc, size=(width, height), text=_draw(doc, width, height))
    text: Text = _DRAWN["text"]
    return text


def _draw(doc: dict[str, Any], width: int, height: int) -> Text:
    """The demo's line chart of the history's days: three lines in the demo's colours."""
    points = days(doc.get("history") or [])
    if not points:
        return Text("No history kept yet: the chart starts with the first day measured on main.", style="dim")
    xs = list(range(len(points)))
    plotext.clear_figure()
    plotext.theme("clear")
    # plotext caps a chart at the size of the terminal it runs in; the view's own width counts here.
    plotext.limit_size(width=False, height=False)
    plotext.plotsize(width, height)
    top = 1
    for key, label, colour in LINES:
        ys = [p[key] or 0 for p in points]
        top = max(top, *ys)
        plotext.plot(xs, ys, marker="braille", label=label, color=colour)
    plotext.xticks(xs, [short(p["day"]) for p in points])
    plotext.ylim(0, top * 1.15)
    plotext.title(f"Last {len(points)} days on main, one commit per day (its last)")
    return Text.from_ansi(plotext.build())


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
