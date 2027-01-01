"""Each reason the stop guard gives for refusing a stop, pinned one case at a time (issue #2357)."""

from __future__ import annotations

import json
import pathlib
import time
from typing import TYPE_CHECKING, cast

from dev_org.adapters.agents import stop_guard
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.adapters.agents.stop_guard import StopGuard
from dev_org.core.delivery.steps.delivery import on_main

if TYPE_CHECKING:
    from pathlib import Path

BUDGET = 1200.0

#: The most separate paths a function may have, as the quality view counts them.
COMPLEXITY_LIMIT = 10


class _Heads:
    """A head commit that moves only when a test makes a commit."""

    def __init__(self) -> None:
        self.count = 0

    def __call__(self, _workspace: str) -> str:
        return f"sha{self.count}"


def _guard(tmp_path: Path, *, left: float | None, criteria: tuple[str, ...] = ("1", "2")) -> StopGuard:
    deadline = None if left is None else time.monotonic() + left
    return StopGuard(
        workspace=str(tmp_path), criteria=list(criteria), deadline=deadline, head=_Heads(), budget_s=BUDGET
    )


def _prove_all(tmp_path: Path) -> None:
    (tmp_path / "proof.py").write_text("def test_a(): ...\ndef test_b(): ...\n")
    (tmp_path / ".devorg").mkdir()
    report = {"criteria": {"1": "proof.py::test_a", "2": "proof.py::test_b"}}
    (tmp_path / ".devorg" / "report.json").write_text(json.dumps(report))


def test_a_guard_without_a_deadline_never_blocks(tmp_path: Path) -> None:
    assert _guard(tmp_path, left=None).block_reason() is None


def test_open_criteria_block_the_first_stop(tmp_path: Path) -> None:
    reason = _guard(tmp_path, left=1000).block_reason()
    assert reason is not None
    assert reason.startswith("Acceptance criteria 1, 2 still have no evidence")


def test_open_criteria_block_a_stalled_early_stop_with_the_again_reason(tmp_path: Path) -> None:
    guard = _guard(tmp_path, left=1000)
    guard.block_reason()
    reason = guard.block_reason()
    assert reason is not None
    assert reason.startswith("You stopped again with no new commit, but criteria 1, 2")


def test_a_stalled_stop_past_half_the_time_may_end(tmp_path: Path) -> None:
    guard = _guard(tmp_path, left=500)
    assert guard.block_reason() is not None
    assert guard.block_reason() is None


def test_a_stop_under_five_minutes_left_may_end(tmp_path: Path) -> None:
    assert _guard(tmp_path, left=200).block_reason() is None


def test_a_proven_report_lets_the_stop_end(tmp_path: Path) -> None:
    _prove_all(tmp_path)
    guard = _guard(tmp_path, left=1000)
    cast("_Heads", guard.head).count += 1  # the session committed its work
    assert guard.block_reason("All done.") is None


def test_a_proven_first_stop_with_no_commit_blocks_with_the_uncommitted_reason(tmp_path: Path) -> None:
    _prove_all(tmp_path)
    reason = _guard(tmp_path, left=1000).block_reason("All done.")
    assert reason is not None
    assert reason.startswith("Your report proves every criterion, but this session has made no commit")


def test_a_second_proven_stop_on_a_branch_already_ahead_of_main_may_end(tmp_path: Path) -> None:
    """An earlier attempt's work is on the branch: no filler test is asked for (issue #5276)."""
    _prove_all(tmp_path)
    guard = _guard(tmp_path, left=1000)
    guard.inherited = True
    first = guard.block_reason("All done.")
    assert first is not None
    assert "say exactly which commit does" in first
    assert guard.block_reason("Commit abc holds it.") is None


def test_a_second_proven_stop_on_a_fresh_branch_is_still_sent_on(tmp_path: Path) -> None:
    _prove_all(tmp_path)
    guard = _guard(tmp_path, left=1000)
    guard.inherited = False
    guard.block_reason("All done.")
    reason = guard.block_reason("All done.")
    assert reason is not None
    assert reason.startswith("You stopped again with no commit")


def test_a_branch_ahead_of_main_with_no_new_commit_goes_on_to_its_pull_request() -> None:
    """The ending for work already on main stays out of the way, so the pull request opens (issue #5276)."""
    counts = {"remote": "origin\n", "rev-list": "2\n"}
    branch = on_main.Branch("5276", "t-GH-5276", "sha-before", "", report=None)
    assert on_main.end_on_main(lambda *args: counts[args[0]], object(), branch) is None


def test_ahead_of_main_is_false_outside_a_repository(tmp_path: Path) -> None:
    assert stop_guard.ahead_of_main(str(tmp_path)) is False


def test_a_proven_report_with_an_early_admission_blocks_with_the_admitted_reason(tmp_path: Path) -> None:
    _prove_all(tmp_path)
    reason = _guard(tmp_path, left=1000).block_reason("I have not verified the last step.")
    assert reason is not None
    assert reason.startswith('Your last message says "have not verified"')


def test_a_proven_report_with_a_late_admission_may_end(tmp_path: Path) -> None:
    _prove_all(tmp_path)
    assert _guard(tmp_path, left=500).block_reason("I have not verified the last step.") is None


def test_a_turn_without_criteria_is_sent_on_once_early(tmp_path: Path) -> None:
    guard = _guard(tmp_path, left=1000, criteria=())
    reason = guard.block_reason()
    assert reason is not None
    assert reason.startswith("You stopped with no new commit and about 16 minutes left")
    assert guard.block_reason() is None


def test_a_turn_without_criteria_may_end_late(tmp_path: Path) -> None:
    assert _guard(tmp_path, left=500, criteria=()).block_reason() is None


def test_block_reason_stays_within_the_complexity_limit() -> None:
    """The quality view's own count, stricter than ruff's, holds the guard's answer at 10 or less."""
    source = pathlib.Path(stop_guard.__file__)
    facts = PythonAdapter().read(source.parent.parent, source)
    counts = {func.name: func.complexity for func in facts.functions or ()}
    assert counts["block_reason"] is not None
    assert counts["block_reason"] <= COMPLEXITY_LIMIT
