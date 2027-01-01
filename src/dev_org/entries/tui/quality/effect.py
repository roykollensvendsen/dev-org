"""What decoupling did for deliveries, drawn under the Quality tab's Summary (issue #4190).

``dev-org quality --json`` keeps a ``delivery_effect`` block (issue #3742):
the median modules a merged delivery touched, the share of pull requests whose
first CI run was red, and the median attempts per merged issue, for the last 7
days and the 7 days before. This file draws those three as a small table, each
value with the number of deliveries it is read from. A week without any shows
a dash, never 0, because nothing was measured.
"""

from __future__ import annotations

from typing import Any

from rich.table import Table
from rich.text import Text

#: The three measures, in the order the table lists them, with their names on the tab.
MEASURES = (
    ("modules_per_merged_delivery", "modules per merged delivery"),
    ("first_ci_red_share", "first CI run red"),
    ("attempts_per_merged_issue", "attempts per merged issue"),
)
#: The two weeks, the newest first, with their column headers.
WEEKS = (("last_7_days", "this week"), ("7_days_before", "last week"))
#: What a value shows when its week had no deliveries.
DASH = "\u2013"
TITLE = "What decoupling did for deliveries"
#: The first column's header: what "from N" after each value means.
READ_FROM = "value from N deliveries"


def number(key: str, value: object) -> str:
    """A measure's value as the tab shows it: a share in percent, a median whole or with one decimal."""
    if value is None:
        return DASH
    amount = float(str(value))
    if key == "first_ci_red_share":
        return f"{100 * amount:.0f}%"
    return f"{amount:.0f}" if amount.is_integer() else f"{amount:.1f}"


def cell(key: str, reading: object) -> Text:
    """One week's value of one measure, and how many deliveries it is read from."""
    record = reading if isinstance(reading, dict) else {}
    value = record.get("value")
    count = int(record.get("deliveries") or 0)
    shown = number(key, value)
    return Text.assemble(
        (f"{shown:>4}", "dim" if value is None else "bold"),
        (f"  from {count}", "dim"),
    )


def _week(effect: dict[str, Any], week: str) -> dict[str, Any]:
    """One week's measures; empty when the block lacks that week."""
    found = effect.get(week)
    return found if isinstance(found, dict) else {}


def table(doc: dict[str, Any]) -> Table | None:
    """The three measures for this week and last week; None when the document holds no such block."""
    effect = doc.get("delivery_effect")
    if not isinstance(effect, dict):
        return None
    out = Table(box=None, padding=(0, 2, 0, 1), title=f"[b]{TITLE}[/b]", title_justify="left")
    out.add_column(READ_FROM, style="dim", header_style="dim", no_wrap=True)
    for _, header in WEEKS:
        out.add_column(header, no_wrap=True)
    for key, name in MEASURES:
        out.add_row(name, *(cell(key, _week(effect, week).get(key)) for week, _ in WEEKS))
    return out
