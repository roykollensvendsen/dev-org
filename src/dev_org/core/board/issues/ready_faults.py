"""The ready issues whose text has a fault, for the overview to name (BOARD-R51, issue #5701).

An issue marked ``ready`` that breaks the slice grammar stands unpicked, and
the overview the operator reads said nothing about why. This module finds
each such open issue and the first fault the issue parser gives it, in the
parser's own words. An epic is a plan, never a delivery, so it is left out;
so is an issue whose text earns only a note, because a note never holds an
issue back (BOARD-R6).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.model.names.labels import READY_LABEL, TYPE_EPIC_LABEL
from dev_org.model.slices.slice_faults import parse_issue

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.model.board.board import BoardIssue


@dataclass(frozen=True)
class ReadyFault:
    """One ready issue with a fault: its number and the parser's code and words for the first fault."""

    number: str
    code: str
    words: str

    def document(self) -> dict[str, object]:
        """The finding as the status document carries it."""
        return {"issue": int(self.number), "code": self.code, "words": self.words}


def ready_faults(issues: Iterable[BoardIssue]) -> list[ReadyFault]:
    """Each open, ready, non-epic issue whose text has a fault, by issue number."""
    found = [finding for issue in issues if (finding := _first_fault(issue)) is not None]
    return sorted(found, key=lambda finding: int(finding.number))


def _first_fault(issue: BoardIssue) -> ReadyFault | None:
    """The first fault of one ready delivery, or None when it is not one or has none."""
    if READY_LABEL not in issue.labels or TYPE_EPIC_LABEL in issue.labels:
        return None
    faults = parse_issue(issue.body, title=issue.title, labels=issue.labels).faults
    if not faults:
        return None
    return ReadyFault(number=issue.external_id, code=faults[0].code, words=faults[0].words)


__all__ = ["ReadyFault", "ready_faults"]
