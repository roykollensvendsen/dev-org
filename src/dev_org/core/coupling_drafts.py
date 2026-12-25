"""Idle lanes get a coupling issue drafted from the costliest import (issue #4205).

When fewer issues are ready than lanes, the idle groom round files one issue
for the import edge whose removal alone lowers propagation cost most, among
those no open issue names yet. :func:`dev_org.core.backlog_groom.coupling_draft`
decides the text and the limits; this module counts the drafts of the day and
files through the board the caller hands in (ADR-DEV-012).
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from dev_org.core.backlog_groom import coupling_draft
from dev_org.core.board import slice_reasons
from dev_org.core.labels import TYPE_DELIVERY_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.core.board import BoardIssue
    from dev_org.core.guide_trim import TrimBoard

    Emit = Callable[[str, dict[str, object]], None]

#: The labels a coupling issue is filed with; the operator still marks it ready.
COUPLING_LABELS = (TYPE_DELIVERY_LABEL, "prio:2")
#: How many of the costliest edges are read each round.
EDGES_READ = 20


class CouplingDrafter:
    """Files at most two coupling issues a day while lanes lack ready work."""

    def __init__(
        self,
        board: Callable[[], TrimBoard],
        edges: Callable[[int], Sequence[dict[str, Any]]],
        *,
        today: Callable[[], date] = date.today,
    ) -> None:
        """Keep the board and the edge ranking the caller chose; ``today`` names the day."""
        self._board, self._edges, self._today = board, edges, today
        self._filed: dict[date, int] = {}
        #: The titles filed, so an edge is not drafted twice before the board shows it.
        self._titles: list[str] = []

    def __call__(self, issues: Sequence[BoardIssue], emit: Emit, *, lanes: int) -> str | None:
        """File the day's next coupling issue when ``lanes`` outnumber the ready issues."""
        idle = lanes - sum(1 for issue in issues if not slice_reasons(issue, issues))
        day = self._today()
        open_text = "\n".join([*self._titles, *(f"{issue.title}\n{issue.body}" for issue in issues)])
        draft = coupling_draft(
            self._edges(EDGES_READ), open_text, idle_lanes=idle, drafted_today=self._filed.get(day, 0)
        )
        if draft is None:
            return None
        title, body = draft
        number = self._board().file_main_issue(title=title, body=body, labels=COUPLING_LABELS)
        self._filed[day] = self._filed.get(day, 0) + 1
        self._titles.append(f"{title}\n{body}")
        emit("backlog.coupling_filed", {"issue": number, "title": title})
        return number
