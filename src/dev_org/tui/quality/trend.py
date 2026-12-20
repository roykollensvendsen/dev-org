"""The Quality tab's Coverage and Ratchet & trend views (issue #1702).

Pure functions, no widget, drawn after the approved demo
``docs/design/tui-demo/quality_demo.py``: Coverage lists the modules whose
lines and branches the tests run least, and Ratchet & trend shows each
measure per day on main from the kept history, the ratchet's state
(switched-off rules may never rise), and a mark on a day the quality profile
changed.
"""

from __future__ import annotations

import itertools
from typing import Any

from rich.text import Text

COVERAGE = "Coverage"
TREND = "Ratchet & trend"
#: Coverage's columns: header and width.
COVERAGE_COLUMNS = (("module", 28), ("layer", 11), ("lines", 8), ("covered", 8), ("", 40))
#: The trend's columns: header and width.
TREND_COLUMNS = (
    ("day", 6),
    ("grade", 5),
    ("switched off", 12),
    ("CC > 10", 8),
    ("over 800", 8),
    ("lines", 8),
    ("coverage", 8),
    ("ratchet", 8),
    ("profile", 24),
)
#: A measure not measured, drawn as the demo's dash.
NONE = "\N{EN DASH}"
#: The bar of a module's coverage, in characters.
BAR = 40
#: Coverage at or above this is green, at or above WARN yellow, below it red.
GOOD = 80
WARN = 70
#: The first columns hold words and sit left; the rest hold numbers.
WORD_COLUMNS = 2
#: The fewest days that make a trend.
MIN_DAYS = 2


def columns(spec: tuple[tuple[str, int], ...]) -> list[tuple[Text | str, int]]:
    """Headers and widths, the numbers right-aligned."""
    return [
        (Text(label, justify="left" if i < WORD_COLUMNS else "right"), w) for i, (label, w) in enumerate(spec)
    ]


def _colour(share: float) -> str:
    if share >= GOOD:
        return "green"
    return "yellow" if share >= WARN else "red"


def _bar(share: float) -> Text:
    full = round(share / (100 / BAR))
    return Text("█" * full, style=_colour(share)) + Text("░" * (BAR - full), style="dim")


def least_covered(doc: dict[str, Any]) -> list[tuple[str, list[Text]]]:
    """Every measured module, the least covered first and the larger first among equals."""
    mods = [m for m in doc.get("modules", []) if m.get("coverage") is not None]
    mods.sort(key=lambda m: (m["coverage"], -m.get("lines", 0)))
    return [
        (
            str(m["module"]),
            [
                Text(str(m["module"])[:28]),
                Text(str(m.get("layer", "")), style="dim"),
                Text(f"{m.get('lines', 0):,}", justify="right"),
                Text(f"{m['coverage']:.1f}%", style=_colour(m["coverage"]), justify="right"),
                _bar(m["coverage"]),
            ],
        )
        for m in mods
    ]


def coverage_title(doc: dict[str, Any]) -> str:
    """Coverage's title: the system's share, or how to get one."""
    share = doc.get("system", {}).get("coverage")
    if share is None:
        return "Coverage: not measured. Run the tests with --cov and measure again."
    return f"Lines and branches the tests run: {share:.1f}% of the system, least covered first"


def per_day(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The last record of each day on main, oldest first."""
    days: dict[str, dict[str, Any]] = {}
    for rec in sorted(records, key=lambda r: str(r.get("measured_at", ""))):
        days[str(rec.get("measured_at", ""))[:10]] = rec
    return list(days.values())


def _profile(rec: dict[str, Any]) -> str:
    p = rec.get("profile") or {}
    return f"{p.get('name', '?')} v{p.get('version', '?')}"


def _number(value: float | None, fmt: str = "{:,}") -> Text:
    return Text(NONE if value is None else fmt.format(value), justify="right")


def _ratchet(was: dict[str, Any] | None, now: dict[str, Any]) -> Text:
    """Held when switched-off rules did not rise since the day before, broken when they did."""
    before = (was or {}).get("noqa")
    after = now.get("noqa")
    if before is None or after is None:
        return Text(NONE, style="dim", justify="right")
    if after > before:
        return Text("broken", style="bold red", justify="right")
    return Text("held", style="green", justify="right")


def _day_cells(rec: dict[str, Any], was: dict[str, Any] | None) -> list[Text]:
    s = rec.get("system") or {}
    changed = was is not None and _profile(was) != _profile(rec)
    day = str(rec.get("measured_at", ""))
    cov = s.get("coverage")
    return [
        Text(f"{day[8:10]}.{day[5:7]}"),
        Text(str(s.get("grade") or NONE)),
        _number(s.get("noqa")),
        _number(s.get("over_10")),
        _number(s.get("files_over_800")),
        _number(s.get("lines")),
        _number(cov, "{:.1f}%"),
        _ratchet(None if was is None else was.get("system"), s),
        Text(f"◆ {_profile(rec)}", style="bold magenta") if changed else Text(_profile(rec), style="dim"),
    ]


def trend_rows(records: list[dict[str, Any]]) -> list[tuple[str, list[Text]]]:
    """One row per day on main, the newest first; a day the profile changed is marked ◆."""
    days = per_day(records)
    befores: list[dict[str, Any] | None] = [None, *days[:-1]]
    out = [
        (str(rec.get("commit", i)), _day_cells(rec, was))
        for i, (rec, was) in enumerate(zip(days, befores, strict=True))
    ]
    return out[::-1]


def trend_title(records: list[dict[str, Any]]) -> str:
    """The trend's title: how many days, and whether the ratchet held over them."""
    days = per_day(records)
    if len(days) < MIN_DAYS:
        return "Ratchet & trend: only one day is measured; there is no history yet."
    noqa = [(r.get("system") or {}).get("noqa") for r in days]
    rose = any(b > a for a, b in itertools.pairwise(noqa) if a is not None and b is not None)
    state = "broken: switched-off rules rose" if rose else "held: switched-off rules never rose"
    return f"Ratchet & trend over {len(days)} days on main: the ratchet {state}"
