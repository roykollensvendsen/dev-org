"""Build the scenario commands' GitHub side (issue #3552, issue #3609, epic #3322).

This is a composition root in the service layer, so the commands take the
board and the watch from here and import no adapter themselves.

The scenario commands drive a test project through made-up issues. They
know only the scenario contract: a board typed ``ScenarioBoard`` and a case
watch typed ``CaseWatch``. This module is the one place that chooses and
builds the adapters behind them: ``GhScenarioBoard`` for the board, and
``GhCaseWatch`` read as the GitHub App with the hub's own trace beside it.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.scenario.board import GhScenarioBoard
from dev_org.adapters.gateway.scenario.watch import GhCaseWatch
from dev_org.core.merge.gate.comments import (
    FAULT_WORDS,
    SPLIT,
    STOPPED,
    comment_kind,
    newest_not_a_slice_codes,
)
from dev_org.foundation.state.trace_records.trace import read_trace
from dev_org.service import settings
from dev_org.service.hosts import gh_app_run

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from dev_org.core.generation.scenarios.scenario_door import CaseNotes, ScenarioBoard
    from dev_org.model.contracts.adapter_contracts.scenario import CaseObservation, CaseWatch


def attempts_ended(records: Iterable[Mapping[str, object]], number: str, since: datetime) -> int:
    """How many attempts on one issue have ended since ``since``, as the hub's trace tells it.

    GitHub shows nothing of an attempt that failed its local checks, so the
    trace is the one place that names every ending. Older endings are left
    out: they belong to another project's issue with the same number.
    """
    return len(
        {
            record["attempt_id"]
            for record in records
            if record.get("event_type") == "delivery.ended"
            and record.get("task_id") == f"t-GH-{number}"
            and record.get("attempt_id")
            and datetime.fromisoformat(str(record.get("occurred_at"))) >= since
        }
    )


class RigCaseWatch:
    """What GitHub says of an issue, with the ended attempts the hub's own trace holds."""

    def __init__(self, board: CaseWatch, trace: Path) -> None:
        """Watch through ``board``, counting the attempts ``trace`` sees end from now on."""
        self._board = board
        self._trace = trace
        self._since = datetime.now(UTC)
        self._ended: dict[str, int] = {}

    def observe(self, number: str) -> CaseObservation:
        """The issue as GitHub shows it; a merged one with its count of ended attempts."""
        seen = self._board.observe(number)
        if seen.outcome != "merged":
            return seen
        # The trace is long and a merge is final, so it is read once per issue.
        if number not in self._ended:
            self._ended[number] = attempts_ended(read_trace(self._trace), number, self._since)
        return replace(seen, attempts_ended=self._ended[number])


class IssueNotes:
    """dev-org's own notes on an issue, read by the comment rules the review side keeps (issue #6436)."""

    def split(self, comments: Sequence[str]) -> bool:
        """Whether the issue carries dev-org's split note."""
        return any(comment_kind(body) == SPLIT for body in comments)

    def stopped(self, comments: Sequence[str]) -> bool:
        """Whether the issue carries dev-org's stop note."""
        return any(comment_kind(body) == STOPPED for body in comments)

    def faults(self, comments: Sequence[str]) -> str:
        """The faults the newest refusal note names, in the words ``issue-check`` uses, or nothing."""
        codes = newest_not_a_slice_codes(comments) or ()
        return "; ".join(FAULT_WORDS.get(code, code) for code in codes)


def case_notes() -> CaseNotes:
    """The reader of dev-org's notes a scenario run judges each case by."""
    return IssueNotes()


def scenario_board(repo: str) -> ScenarioBoard:
    """The test project's board for ``repo``, through ``gh``."""
    return GhScenarioBoard(repo)


def case_watch(repo: str) -> CaseWatch:
    """The watch for ``repo``: ``gh`` reading as the GitHub App (issue #1679), and the hub's trace."""
    return RigCaseWatch(GhCaseWatch(repo, gh_app_run.run_gh), Path(settings.CONFIG_DIR) / "follow.jsonl")
