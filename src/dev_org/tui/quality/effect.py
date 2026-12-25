"""What decoupling did for deliveries, under the Quality tab's Summary (issue #4194).

Pure functions, no widget. ``dev-org quality --json`` carries a
``delivery_effect`` block (issue #3742): for the last 7 days and the 7 days
before, the median modules a merged delivery touched, the share of pull
requests whose first CI verdict was red, and the median attempts per merged
issue, each with the number of deliveries it is read from. This draws them as
four lines, with an arrow that says whether this week is better or worse. For
all three a lower number is better. A week without deliveries shows ``-``,
never ``0``.
"""

from __future__ import annotations

from typing import Any

from rich.text import Text

TITLE = "What decoupling did for deliveries"
#: The measures, top to bottom: the key in the document, its label, and whether it is a share.
MEASURES = (
    ("modules_per_merged_delivery", "modules a merged delivery touched", False),
    ("first_ci_red_share", "pull requests red on their first CI", True),
    ("attempts_per_merged_issue", "attempts per merged issue", False),
)
#: The widths of the label and of each week's cell.
LABEL, CELL = 38, 16
#: What a week without deliveries shows in place of a number.
NONE = "-"
#: The arrow, its word and colour, for a lower, higher and equal number this week.
BETTER, WORSE, SAME = ("↓ better", "green"), ("↑ worse", "red"), ("= same", "dim")


def number(value: float | None, *, share: bool) -> str:
    """The value as shown: a share as a whole per cent, a median without a needless '.0', or '-'."""
    if value is None:
        return NONE
    if share:
        return f"{float(value) * 100:.0f}%"
    return f"{float(value):g}"


def cell(week: dict[str, Any], *, share: bool) -> str:
    """One week's value and how many deliveries it is read from, as '2 from 5'; '-' for none."""
    value = week.get("value")
    if value is None:
        return NONE
    return f"{number(value, share=share)} from {int(week.get('deliveries') or 0)}"


def arrow(now: float | None, before: float | None) -> tuple[str, str]:
    """Whether this week got better or worse than the week before; nothing when a week has no number."""
    if now is None or before is None:
        return "", ""
    if now == before:
        return SAME
    return BETTER if now < before else WORSE


def _row(label: str, now: dict[str, Any], before: dict[str, Any], *, share: bool) -> Text:
    sign, style = arrow(now.get("value"), before.get("value"))
    return Text.assemble(
        f" {label:<{LABEL}}",
        f"{cell(now, share=share):<{CELL}}",
        f"{cell(before, share=share):<{CELL}}",
        (sign, style),
    )


def lines(doc: dict[str, Any]) -> Text | None:
    """The title line and one line per measure; None when the document carries no delivery effect."""
    effect = doc.get("delivery_effect")
    if not isinstance(effect, dict):
        return None
    now, before = effect.get("last_7_days") or {}, effect.get("7_days_before") or {}
    head = Text.assemble(
        (f" {TITLE:<{LABEL}}", "bold"), (f"{'last 7 days':<{CELL}}{'7 days before':<{CELL}}", "dim")
    )
    rows = [
        _row(label, now.get(key) or {}, before.get(key) or {}, share=share) for key, label, share in MEASURES
    ]
    return Text("\n").join([head, *rows])
