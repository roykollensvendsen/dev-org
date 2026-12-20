"""The Quality tab's Ratchet & trend view: each measure per day on main (issue #1702).

Pure functions, no widget, drawn after the approved demo
``docs/design/tui-demo/quality_demo.py``: one row per day, newest first, with
the switched-off rules the ratchet holds down, the measures the grades count,
and a mark on a day where the quality profile changed, since a new profile
measures differently. The line under it says whether the ratchet held.
"""

from __future__ import annotations

from itertools import pairwise
from typing import Any

from rich.text import Text

VIEW = "Ratchet & trend"
TITLE = "Each measure per day on main, newest first; the ratchet holds switched-off rules down"
#: The columns, left to right: header and width.
COLUMNS = (
    ("day", 6),
    ("commit", 9),
    ("noqa", 6),
    ("ratchet", 8),
    ("CC>10", 6),
    ("share", 6),
    ("big", 4),
    ("lines", 8),
    ("cov%", 6),
    ("profile", 24),
)
NONE = "\N{EN DASH}"
#: The fewest days that make a trend.
TREND_DAYS = 2
#: What '?' says about the view.
EXPLAIN = (
    "Ratchet & trend: one row per day on main, newest first.\n"
    "noqa: places where a complexity rule is switched off by hand; the ratchet says they may never rise.\n"
    "ratchet: = held, ↓ fell, ↑ rose (broken) since the day before.\n"
    "CC>10 and share: functions with complexity over 10, and their share of all functions.\n"
    "big: files over 800 lines.  lines: lines of code.  cov%: lines and branches the tests run.\n"
    "profile: ◆ marks a day the quality profile changed, so the measures before it count differently."
)


def _profile(rec: dict[str, Any]) -> str:
    p = rec.get("profile")
    if isinstance(p, dict):
        return f"{p.get('name', '')} {p.get('version', '')}".strip()
    return str(p or "")


def point(rec: dict[str, Any]) -> dict[str, Any]:
    """One history record as a day's measures, from a full record or the demo's flat one."""
    s = rec.get("system", rec)
    return {
        "day": str(rec.get("day") or rec.get("measured_at") or "")[:10],
        "commit": str(rec.get("commit", ""))[:8],
        "noqa": s.get("noqa"),
        "over_10": s.get("over_10"),
        "functions": s.get("functions"),
        "files_over_800": s.get("files_over_800"),
        "lines": s.get("lines"),
        "coverage": s.get("coverage"),
        "profile": _profile(rec),
    }


def days(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The last measure of each day, oldest first."""
    by_day: dict[str, dict[str, Any]] = {}
    for rec in history:
        p = point(rec)
        by_day[p["day"]] = p
    return [by_day[d] for d in sorted(by_day)]


def step(before: int | None, now: int | None) -> Text:
    """The ratchet on one day: = held, ↓ fell, ↑ rose; a dash with nothing to compare."""
    if before is None or now is None:
        return Text(NONE, style="dim", justify="center")
    if now > before:
        return Text("↑ rose", style="bold red", justify="center")
    if now < before:
        return Text("↓", style="green", justify="center")
    return Text("=", style="dim", justify="center")


def columns() -> list[tuple[Text, int]]:
    """Every column's header and width."""
    return [(Text(label), width) for label, width in COLUMNS]


def _num(value: float | None, fmt: str = "{:,}") -> Text:
    if value is None:
        return Text(NONE, justify="right", style="dim")
    return Text(fmt.format(value), justify="right")


def _share(p: dict[str, Any]) -> Text:
    if not p["functions"] or p["over_10"] is None:
        return _num(None)
    return _num(100 * p["over_10"] / p["functions"], "{:.1f}%")


def cells(p: dict[str, Any], before: dict[str, Any] | None) -> list[Text]:
    """One day's row; the profile is marked ◆ when it differs from the day before."""
    changed = before is not None and before["profile"] != p["profile"]
    profile = Text(("◆ " if changed else "  ") + p["profile"], style="bold yellow" if changed else "dim")
    return [
        Text(f"{p['day'][8:10]}.{p['day'][5:7]}"),
        Text(p["commit"], style="dim"),
        _num(p["noqa"]),
        step(before["noqa"] if before else None, p["noqa"]),
        _num(p["over_10"]),
        _share(p),
        _num(p["files_over_800"]),
        _num(p["lines"]),
        _num(p["coverage"], "{:.1f}"),
        profile,
    ]


def rows(doc: dict[str, Any]) -> list[tuple[str, list[Text]]]:
    """Every day, newest first."""
    points = days(doc.get("history") or [])
    out = [(p["day"], cells(p, points[i - 1] if i else None)) for i, p in enumerate(points)]
    return out[::-1]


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
