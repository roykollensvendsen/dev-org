"""The Quality tab's Summary shows what decoupling did for deliveries (issue #3885).

Pure functions, no widget. ``dev-org quality --json`` carries a
``delivery_effect`` block (issue #3742): for the last 7 days and the 7 days
before, the median modules a merged delivery touched, the share of pull
requests whose first CI result was red, and the median attempts per merged
issue. Each value names how many deliveries it is read from. These lines draw
that block under the Summary, one line per effect; a week without deliveries
shows ``-``, never 0.
"""

from __future__ import annotations

from typing import Any

from rich.text import Text

#: The block's two weeks, as the lines name them.
WEEKS = (("last_7_days", "this week"), ("7_days_before", "last week"))
#: Each effect's key in the block and the words that name it, in the order drawn.
EFFECTS = (
    ("modules_per_merged_delivery", "modules per merged delivery"),
    ("first_ci_red_share", "first CI red"),
    ("attempts_per_merged_issue", "attempts per merged issue"),
)
#: The name column's width, so the weeks line up under each other.
NAME = 28
#: One week's column: wide enough for "100% (9999 deliveries)" and a gap before the next week.
WEEK = 25
#: What a week without any delivery shows.
NO_DATA = "-"


def value(key: str, cell: dict[str, Any] | None) -> str:
    """One week's value of one effect: a share as per cent, a median as a number, ``-`` without data."""
    number = (cell or {}).get("value")
    if number is None:
        return NO_DATA
    if key == "first_ci_red_share":
        return f"{float(number) * 100:.0f}%"
    return f"{float(number):g}"


def week(key: str, cell: dict[str, Any] | None) -> str:
    """One week's value followed by how many deliveries it is read from."""
    count = int((cell or {}).get("deliveries") or 0)
    noun = "delivery" if count == 1 else "deliveries"
    return f"{value(key, cell)} ({count} {noun})"


def lines(doc: dict[str, Any]) -> Text:
    """The three effects, this week and last, one line each; empty when the document has no block."""
    block = doc.get("delivery_effect")
    if not isinstance(block, dict):
        return Text()
    out = Text(" What decoupling did for deliveries", style="bold")
    for key, name in EFFECTS:
        out.append(f"\n  {name:<{NAME}}")
        for week_key, label in WEEKS:
            out.append(f"{label} ", style="dim")
            out.append(f"{week(key, (block.get(week_key) or {}).get(key)):<{WEEK}}")
    return out
