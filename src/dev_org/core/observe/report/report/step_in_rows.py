"""The step-ins of an iteration, one row each: when, on which issue, and what kind (GEN-R54).

The delivery numbers say how often the owner stepped in; these rows say
where and how, so a reader sees which deliveries needed help. The fold of
the log in :mod:`dev_org.core.observe.report.report.totals` makes one row for each step-in
it counts, so the count and the rows cannot differ. A report without the
rows, such as one written before they existed, has ``None`` instead.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final

#: The owner's words sent into a running delivery.
SAID: Final = "said"
#: The owner's answer to a delivery's question or stop, never to an approval.
ANSWERED: Final = "answered"
#: An attempt the owner stopped.
STOPPED: Final = "stopped"
#: The owner's change to the issue of a running delivery (GEN-R25).
EDITED: Final = "edited"


@dataclass(frozen=True)
class StepInRow:
    """One time the owner stepped in; a time or an issue not known is ``None``."""

    at: datetime | None
    issue: int | None
    kind: str


def step_ins_out(rows: tuple[StepInRow, ...] | None) -> list[dict[str, object]] | None:
    """The rows as JSON data; ``None`` stays unknown."""
    if rows is None:
        return None
    return [
        {"at": row.at.isoformat() if row.at else None, "issue": row.issue, "kind": row.kind} for row in rows
    ]


def step_ins_in(data: object) -> tuple[StepInRow, ...] | None:
    """Read the rows back; anything but a list reads as unknown."""
    if not isinstance(data, list):
        return None
    return tuple(_row_in(item) for item in data if isinstance(item, Mapping))


def _row_in(item: Mapping[str, object]) -> StepInRow:
    """One row from its JSON object."""
    issue = item.get("issue")
    return StepInRow(
        at=_time_in(item.get("at")),
        issue=issue if isinstance(issue, int) else None,
        kind=str(item.get("kind") or "unknown"),
    )


def _time_in(value: object) -> datetime | None:
    """A row's time, or ``None`` when it cannot be read."""
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


__all__ = ["ANSWERED", "EDITED", "SAID", "STOPPED", "StepInRow", "step_ins_in", "step_ins_out"]
