"""Hand an issue to a person after its groom proposal failed twice (issue #3534).

The idle lane spends itself on the highest-priority issue that waits on a
split or a section. When the engine's proposal for that issue keeps failing,
the issue stays first and the lane never reaches the issues behind it: from
21 December the lane tried one issue 72 times while four others waited.

:class:`FailedProposals` counts the failures per issue. At the second it
calls the caller's ``hold`` callable, which puts ``stopped`` on the issue
with a comment quoting the last error, and writes ``backlog.groom_held``. A
held issue is passed over from then on, even before the board is read again,
so the next idle pass takes the next issue in priority order. Writing the
label and the comment is the caller's job (ADR-DEV-012).

The caller may also hand in ``paused``: it names an issue another rule holds
for a time, and the lane passes that one over for as long (issue #3955).

The counts outlive a restarted loop: :meth:`FailedProposals.from_trace`
rebuilds them from the journal, since the loop restarts on every code
advance (issue #4941). A refused issue gives way: the lane takes every other
waiting issue first, and when it comes back to it, the brief quotes the
refusal so the engine is not asked the same way again.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.rate import read_flow_records

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from pathlib import Path

    from dev_org.model.backlog.backlog_groom import Emit, GroomNeed
    from dev_org.model.board.board import BoardIssue

#: How many failed proposals for one issue the lane tries before a person takes it.
MAX_FAILURES = 2

#: The journal kinds that count one failed or refused proposal, as :meth:`FailedProposals.failed` does.
COUNTED = ("split.proposal_refused", "backlog.groom_refused", "backlog.groom_failed")
#: The journal kinds after which an issue's count starts again: it went through, stayed whole, or was held.
RESETS = ("split.kept_whole", "backlog.split_proposed", "backlog.groom_proposed", "backlog.groom_held")
#: The kinds the rebuild reads from the journal (issue #4941).
JOURNAL_EVENTS = (*COUNTED, *RESETS)

#: The split the brief names for a refusal over too many files (skill dev-org-decouple, step 5).
MOVE_THEN_REPOINT = (
    "The refusal says the issue touches more files than one part may. Split it as move, then repoint: "
    "one part moves the code with the old import still working, and a later part repoints the importers."
)


def retry_brief(error: str) -> str:
    """The lines a retried brief adds: the last refusal quoted, and how to answer it (issue #4941)."""
    quoted = "\n".join(f"> {line}" for line in error.splitlines() or [""])
    lines = [
        "An earlier proposal for this issue was refused. Its reason:",
        "",
        quoted,
        "",
        "Do not propose the same again: write a proposal that answers this reason.",
    ]
    if "files" in error and "more than" in error:
        lines.append(MOVE_THEN_REPOINT)
    return "\n".join(lines)


#: Writes the hold on the board: ``stopped`` and the comment, for one issue (issue #4496).
Hold = Callable[["GroomNeed", str], None]


def hold_comment(need: GroomNeed, error: str) -> str:
    """The comment that tells a person why the idle lane stopped on this issue."""
    quoted = "\n".join(f"> {line}" for line in error.splitlines() or [""])
    return (
        f"An idle lane tried {MAX_FAILURES} times to write a {need.kind} proposal for this issue, "
        "and each attempt failed. It now leaves the issue to a person and moves on "
        "to the next waiting issue. The last error was:\n\n"
        f"{quoted}\n\n"
        "The groomer takes it back with the diagnosis `proposal-fails`. "
        "Remove `stopped` to let the idle lane try again."
    )


def _never_paused(_issue: BoardIssue) -> bool:
    return False


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else record


def _error_of(payload: Mapping[str, object]) -> str:
    """The failure's words as the lane counted them: the error, or the reasons joined."""
    reasons = payload.get("reasons")
    if isinstance(reasons, list):
        return "; ".join(str(reason) for reason in reasons)
    return str(payload.get("error") or "")


def _replay(proposals: FailedProposals, record: Mapping[str, object]) -> None:
    """Count one journal record into the failures, or start its issue's count again."""
    kind, payload = str(record.get("event_type") or ""), _payload(record)
    external_id = str(payload.get("external_id") or "")
    if not external_id:
        return
    if kind in COUNTED:
        proposals.counts[external_id] = proposals.counts.get(external_id, 0) + 1
        proposals.errors.setdefault(external_id, []).append(_error_of(payload))
    elif kind == "backlog.groom_held":  # the hold reached the board; its errors stay as the retry's evidence
        proposals.counts.pop(external_id, None)
    elif kind in RESETS:
        proposals.counts.pop(external_id, None)
        proposals.errors.pop(external_id, None)


@dataclass
class FailedProposals:
    """Count failed proposals per issue, and hold an issue at the second."""

    hold: Hold
    counts: dict[str, int] = field(default_factory=dict)
    held: set[str] = field(default_factory=set)
    #: The errors of each issue's failed proposals, the evidence of its hold (issue #3622).
    errors: dict[str, list[str]] = field(default_factory=dict)
    #: Whether another rule holds the issue for a time, asked anew each round (issue #3955).
    paused: Callable[[BoardIssue], bool] = _never_paused

    @classmethod
    def replayed(
        cls,
        records: Iterable[Mapping[str, object]],
        hold: Hold,
        paused: Callable[[BoardIssue], bool] = _never_paused,
    ) -> FailedProposals:
        """The failures the journal ``records`` hold, oldest first, so a restart does not reset them."""
        proposals = cls(hold, paused=paused)
        for record in records:
            _replay(proposals, record)
        return proposals

    @classmethod
    def from_trace(
        cls, trace: Path, hold: Hold, paused: Callable[[BoardIssue], bool] = _never_paused
    ) -> FailedProposals:
        """The failures rebuilt from the loop's journal file when the loop starts (issue #4941)."""
        return cls.replayed(read_flow_records(trace, JOURNAL_EVENTS), hold, paused)

    def in_turn(self, needs: Sequence[GroomNeed]) -> list[GroomNeed]:
        """The needs not held, a refused one after every other, briefed with its last refusal.

        After one refusal the lane takes the next waiting issue before it
        returns, and then never asks the same way again (issue #4941).
        """
        fresh = [
            need for need in needs if not self.is_held(need) and not self.errors.get(need.issue.external_id)
        ]
        again = [need for need in needs if not self.is_held(need) and self.errors.get(need.issue.external_id)]
        return fresh + [
            replace(need, retry=retry_brief(self.errors[need.issue.external_id][-1])) for need in again
        ]

    def is_held(self, need: GroomNeed) -> bool:
        """Whether this issue was already handed to a person, or is held for a time."""
        return need.issue.external_id in self.held or self.paused(need.issue)

    def failed(self, need: GroomNeed, error: str, emit: Emit) -> None:
        """Count one failure; at the limit, hold the issue and journal it."""
        external_id = need.issue.external_id
        self.counts[external_id] = self.counts.get(external_id, 0) + 1
        self.errors.setdefault(external_id, []).append(error)
        if self.counts[external_id] < MAX_FAILURES:
            return
        named: dict[str, object] = {"external_id": external_id, "title": need.issue.title, "kind": need.kind}
        try:
            self.hold(need, hold_comment(need, error))
        except (RuntimeError, OSError, ValueError) as hold_error:  # a failed hold must not stop the loop
            emit("backlog.groom_hold_failed", {**named, "error": str(hold_error)})
            return
        self.held.add(external_id)
        errors = self.errors[external_id][-MAX_FAILURES:]
        emit(
            "backlog.groom_held",
            {**named, "failures": self.counts[external_id], "error": error, "errors": errors},
        )

    def succeeded(self, need: GroomNeed) -> None:
        """Forget the failures of an issue whose proposal went through."""
        self.counts.pop(need.issue.external_id, None)
        self.errors.pop(need.issue.external_id, None)
