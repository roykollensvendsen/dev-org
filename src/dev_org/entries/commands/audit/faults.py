"""The four board faults every look must find, found once on demand (BOARD-R51, issue #6775).

The loop's look finds four things the card repair of BOARD-R21 misses: a ready
issue whose text has a fault, an open pull request of dev-org's own whose issue
is closed, a merged pull request whose issue stays open, and a running delivery
with no sign of life. This module runs the look's own finders over what a
:class:`FaultSource` reads, and writes nothing: the repairs stay with the loop.
The merged pull request left open is the one the stall watch remembers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from dev_org.core.board.issues.ready_faults import ready_faults
from dev_org.core.observe.log.log.schema import QUIET_S
from dev_org.core.observe.watch.stall_memory import MERGED_ISSUE_OPEN

if TYPE_CHECKING:
    from dev_org.core.observe.watch.audit_door import BoardIssue, OpenHold, TraceRow

#: The widest line the text report prints (CLI-R6).
WIDTH = 80

#: The four kinds, in the order BOARD-R51 lists them and the report prints them.
KINDS: tuple[str, ...] = ("ready_fault", "closed_issue_pr", "merged_open", "quiet")


@dataclass(frozen=True)
class Fault:
    """One finding: its kind, the issue it names, and what is wrong in words."""

    kind: str
    issue: str
    words: str

    def line(self) -> str:
        """The finding on one line within :data:`WIDTH` columns."""
        text = f"#{self.issue:<6} {self.kind:<15} {self.words}"
        return text if len(text) <= WIDTH else text[: WIDTH - 3] + "..."

    def document(self) -> dict[str, object]:
        """The finding as the ``dev-org.audit.v1`` object carries it."""
        return {"kind": self.kind, "issue": self.issue, "words": self.words}


class FaultSource(Protocol):
    """What the pass reads; ``open_issues`` raises when the board cannot be read."""

    def open_issues(self) -> list[BoardIssue]:
        """The open issues on the board."""
        ...

    def open_holds(self) -> list[OpenHold]:
        """dev-org's own open pull requests and branches, each with its issue."""
        ...

    def closed_issue_numbers(self) -> set[str]:
        """The numbers of the closed issues."""
        ...

    def stalls(self) -> list[dict[str, object]]:
        """The open stalls the loop's stall watch remembers, each with its rule and subject."""
        ...

    def trace(self) -> list[TraceRow]:
        """Each delivery's state and newest sign of life in the trace."""
        ...


def find_faults(source: FaultSource, now: float) -> list[Fault]:
    """Each of the four faults the board shows now, in the order of :data:`KINDS`."""
    issues = source.open_issues()
    open_numbers = {issue.external_id for issue in issues}
    return [
        *_ready(issues),
        *_closed_issue_prs(source.open_holds(), source.closed_issue_numbers()),
        *_merged_open(source.stalls(), open_numbers),
        *_quiet(source.trace(), open_numbers, now),
    ]


def _ready(issues: list[BoardIssue]) -> list[Fault]:
    """Each ready issue whose text breaks the slice grammar, by the overview's own finder."""
    return [
        Fault("ready_fault", found.number, f"{found.code}: {found.words}") for found in ready_faults(issues)
    ]


def _closed_issue_prs(holds: list[OpenHold], closed: set[str]) -> list[Fault]:
    """Each open pull request of dev-org's own whose issue is closed (GIT-R33)."""
    return [
        Fault("closed_issue_pr", hold.issue, f"PR #{hold.pr} is open, but its issue is closed")
        for hold in holds
        if hold.pr and hold.issue in closed
    ]


def _merged_open(stalls: list[dict[str, object]], open_numbers: set[str]) -> list[Fault]:
    """Each open issue the stall watch found its merged pull request left open (GIT-R24)."""
    numbers = [
        str(stall["subject"]).removeprefix("issue #")
        for stall in stalls
        if stall["rule"] == MERGED_ISSUE_OPEN
    ]
    return [
        Fault("merged_open", number, "its pull request merged, but the issue is open")
        for number in numbers
        if number in open_numbers
    ]


def _quiet(rows: list[TraceRow], open_numbers: set[str], now: float) -> list[Fault]:
    """Each running delivery of an open issue silent for the quiet watch's ten minutes."""
    silences = [(row.number, _silence(row, open_numbers, now)) for row in rows]
    return [
        Fault("quiet", number, f"running, no sign of life for {silent // 60} min")
        for number, silent in silences
        if silent >= QUIET_S
    ]


def _silence(row: TraceRow, open_numbers: set[str], now: float) -> int:
    """How many seconds a running delivery of an open issue has been silent; 0 for any other row."""
    if row.status != "running" or row.number not in open_numbers or row.last_ts is None:
        return 0
    return int(now - row.last_ts)


__all__ = ["KINDS", "WIDTH", "Fault", "FaultSource", "find_faults"]
