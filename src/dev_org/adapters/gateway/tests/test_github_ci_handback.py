"""A red diagnosis PR's fix issue: one priority, and filed once per red head (issue #6386).

On 31 December at 13.52 UTC the merge step filed two fix issues, #6378 and
#6379, for the same red head of PR #6364, and neither carried a priority. The
loop refuses an issue without exactly one priority, so both sat unpicked for
two hours.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.gateway.github_ci_handback import (
    DIAGNOSIS_FIX_LABELS,
    diagnosis_fix_title,
    red_diagnosis_to_delivery_on,
)
from dev_org.adapters.gateway.once_claims import CLAIM_HOLD
from dev_org.model.board.board import BoardIssue, select, slice_reasons

if TYPE_CHECKING:
    from collections.abc import Callable

_BRANCH = "devorg/diagnosis-6360-red-head"
_HEAD = "6364abcdef"


@dataclass
class _Issue:
    title: str
    body: str
    labels: list[str]
    state: str = "open"


class _Board:
    """One red diagnosis PR, and a board of issues as GitHub lists them, each new one only after ``lag`` seconds."""

    def __init__(self, lag: float = 0.0) -> None:
        self.pr: dict[str, object] = {"number": "6364", "branch": _BRANCH, "head_sha": _HEAD, "labels": []}
        self.issues: dict[str, _Issue] = {}
        self.lag = lag
        self._filed: dict[str, float] = {}
        self._lock = threading.Lock()

    def list_open_prs(self) -> list[dict[str, object]]:
        return [self.pr]

    def checks_in_progress(self, *, pr: str) -> bool:
        del pr
        return False

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return [{"name": "checks (3.14)", "head_sha": self.pr["head_sha"], "required": True, "log": "red"}]

    def mark_pr_draft(self, pr: str) -> None:
        raise AssertionError(pr)

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.issues[external_id].labels.append(label)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        raise AssertionError((external_id, body))

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del milestone
        time.sleep(0.05)  # GitHub takes a moment to answer, so passes overlap.
        with self._lock:
            number = str(6378 + len(self.issues))
            self.issues[number] = _Issue(title, body, list(labels))
            self._filed[number] = time.monotonic()
        return number

    def _listed(self, number: str) -> bool:
        return time.monotonic() - self._filed.get(number, -1e9) >= self.lag

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        with self._lock:
            found = [(n, i) for n, i in self.issues.items() if i.state == "open" and label in i.labels]
        shown = [(n, i) for n, i in found if self._listed(n)]
        return [{"number": n, "title": i.title, "labels": list(i.labels)} for n, i in shown]

    def closed_issues_labelled(self, label: str, since: datetime) -> list[dict[str, object]]:
        del label, since
        return []

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        raise AssertionError((external_id, fields))


def _as_picked(issue: _Issue, number: str, labels: list[str] | None = None) -> BoardIssue:
    """The fix issue as the loop's picker reads it from the board."""
    chosen = issue.labels if labels is None else labels
    return BoardIssue(f"GH-{number}", issue.title, frozenset(chosen), body=issue.body)


def test_the_fix_issue_carries_one_priority_and_the_loop_picks_it() -> None:
    """AC1: the filed fix issue has exactly one priority, ``prio:1``, and the loop's picker chooses it."""
    board = _Board()
    assert red_diagnosis_to_delivery_on(lambda: board)() == [("6378", "6364", _HEAD)]
    issue = board.issues["6378"]
    assert [label for label in issue.labels if label.startswith("prio:")] == ["prio:1"]
    fix = _as_picked(issue, "6378")
    assert slice_reasons(fix, [fix]) == []
    assert select([fix]) is fix
    unprioritised = _as_picked(issue, "6378", [label for label in DIAGNOSIS_FIX_LABELS if label != "prio:1"])
    assert slice_reasons(unprioritised, [unprioritised]) == ["not exactly one priority (found none)"]


Handed = list[tuple[str, str, str]]


def _pass_together(hands: list[Callable[[], Handed]]) -> list[Handed]:
    """Run each merge pass in its own thread, all started at once; answer what each handed."""
    start = threading.Barrier(len(hands))
    answers: list[Handed] = [[] for _ in hands]

    def run(at: int) -> None:
        start.wait()
        answers[at] = hands[at]()

    threads = [threading.Thread(target=run, args=(at,)) for at in range(len(hands))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return answers


def test_two_passes_together_or_back_to_back_file_one_fix_issue_on_a_slow_board() -> None:
    """AC2: passes that run at once, or back to back before the board lists the issue, file it once."""
    board = _Board(lag=0.5)
    at_once = _pass_together([red_diagnosis_to_delivery_on(lambda: board) for _ in range(2)])
    assert sorted(at_once) == [[], [("6378", "6364", _HEAD)]]
    assert red_diagnosis_to_delivery_on(lambda: board)() == []
    assert list(board.issues) == ["6378"]
    time.sleep(0.5)
    assert red_diagnosis_to_delivery_on(lambda: board)() == []
    assert list(board.issues) == ["6378"]
    assert board.issues["6378"].title == diagnosis_fix_title("6364", _HEAD)


def test_a_claim_left_by_a_failed_pass_lapses_so_the_head_is_still_handed() -> None:
    """AC2: a claim never followed by an issue stops holding after its hold, so the red head is handed later."""
    board = _Board()
    failed_at = datetime(2026, 12, 31, 13, 52, tzinfo=UTC)
    moments = iter([failed_at, failed_at + timedelta(minutes=10), failed_at + CLAIM_HOLD])
    hand = red_diagnosis_to_delivery_on(lambda: board, clock=lambda: next(moments))

    def failing(**fields: object) -> str:
        raise RuntimeError(fields)

    board.create_issue = failing  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        hand()
    del board.create_issue
    assert hand() == []
    assert hand() == [("6378", "6364", _HEAD)]


def test_an_open_fix_issue_without_a_priority_gets_one_on_the_next_pass() -> None:
    """AC3: a fix issue filed before the priority, still open for the same red head, is given ``prio:1``."""
    board = _Board()
    old = [label for label in DIAGNOSIS_FIX_LABELS if label != "prio:1"]
    board.issues["6378"] = _Issue(diagnosis_fix_title("6364", _HEAD), "## Why", list(old))
    hand = red_diagnosis_to_delivery_on(lambda: board)
    assert hand() == []
    assert board.issues["6378"].labels == [*old, "prio:1"]
    assert hand() == []
    assert board.issues["6378"].labels == [*old, "prio:1"]
