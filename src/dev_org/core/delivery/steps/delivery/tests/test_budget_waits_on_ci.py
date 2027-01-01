"""A draft that waits on CI is never released for budget (issue #1308).

Issues #291 and #274 ended their fifth and sixth attempts with a test this
machine skipped as the only unmet criterion, yet both drafts were released:
the old ``not found`` verdict had spent their attempt budget. These tests run
attempts with a stand-in engine and a chosen outcome, and show that such a
draft stays open while a ``Not met`` draft is still released as before.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery.checks import checks_handback
from dev_org.core.delivery.steps.delivery.tests.test_draft_closes_after_three import (
    _Gateway,
    _git,
    _repo,
    _runner,
    _StepEngine,
)
from dev_org.core.merge.ci import ci_budget
from dev_org.model.board.lifecycle import OUTCOME_FAILED, AttemptOutcome, CriterionEvidence
from dev_org.model.results import attempt_count

if TYPE_CHECKING:
    import pathlib

ISSUE = "GH-1308"
SKIPPED = "Skipped here: `tests/test_pg.py::test_store` needs PostgreSQL; CI decides."
CLAIMED = "Claimed: `tests/test_x.py::test_y` passed; the checks did not."
NOT_MET = "Not met: `tests/test_x.py::test_y` failed."
CHECKED = "Checked: `tests/test_x.py::test_z` passed."


@pytest.fixture(autouse=True)
def _no_fix_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    """These deliveries end after one engine turn, as the tests were written for.

    Without git's 10-second pause (#1959) a 60-second budget leaves room for
    the extra turn that hands red checks back to the engine; that turn has its
    own tests, and here it would only change what the second delivery pushes.
    """
    monkeypatch.setattr(checks_handback, "worth_a_turn", lambda **_: False)


def _outcome(*lines: str, checks_failed: bool = False) -> AttemptOutcome:
    evidence = tuple(CriterionEvidence(n, f"criterion {n}", line) for n, line in enumerate(lines, 1))
    return AttemptOutcome(OUTCOME_FAILED, evidence, checks_failed=checks_failed)


def _with_outcome(monkeypatch: pytest.MonkeyPatch, outcome: AttemptOutcome) -> None:
    """Make every attempt end on ``outcome``, whatever its local checks said."""

    def fixed(**fields: object) -> AttemptOutcome:
        del fields
        return outcome

    monkeypatch.setattr("dev_org.core.delivery.steps.delivery.attempt.attempt_outcome", fixed)


def _failures(work: pathlib.Path) -> int:
    def git(*args: str) -> str:
        return _git(work, *args)

    return attempt_count.failed_since_success(attempt_count.ledger_dir(git), ISSUE)


def test_a_fifth_attempt_with_only_skipped_here_criteria_stays_a_waiting_draft(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1, AC3: past the attempt limit, a draft only CI can judge is kept open, not released."""
    work = _repo(tmp_path)
    gateway, engine = _Gateway(), _StepEngine()
    _with_outcome(monkeypatch, _outcome(CHECKED, SKIPPED))

    result = _runner(tmp_path, work, gateway, engine).deliver(external_id=ISSUE, attempt_number=5)

    assert result["draft"] is True
    assert gateway.released == []
    assert gateway.issue_labels == []
    assert gateway.find_pr(branch=str(result["branch"])) == result["pr"]


def test_a_draft_held_only_by_claimed_criteria_is_not_released_for_budget(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1: three failures in a row on a draft whose unmet criteria are Claimed keep it open."""
    work = _repo(tmp_path)
    gateway, engine = _Gateway(), _StepEngine()
    _with_outcome(monkeypatch, _outcome(CLAIMED, SKIPPED, checks_failed=True))

    for number in (3, 4, 5):
        _runner(tmp_path, work, gateway, engine).deliver(external_id=ISSUE, attempt_number=number)

    assert gateway.released == []


def test_a_fourth_attempt_with_a_not_met_criterion_is_released_as_today(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC3: a draft with a criterion Not met past the limit is released under a partial tag."""
    work = _repo(tmp_path)
    gateway, engine = _Gateway(), _StepEngine()
    _with_outcome(monkeypatch, _outcome(NOT_MET, SKIPPED))

    result = _runner(tmp_path, work, gateway, engine).deliver(external_id=ISSUE, attempt_number=4)

    assert gateway.released == [result["pr"]]
    assert (ISSUE, "needs:split") in gateway.issue_labels


def test_an_attempt_without_not_met_or_a_failing_check_spends_no_budget(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: the ledger counts a Not met attempt, never one CI is left to decide with green checks."""
    work = _repo(tmp_path)
    gateway, engine = _Gateway(), _StepEngine()

    _with_outcome(monkeypatch, _outcome(CHECKED, SKIPPED))
    _runner(tmp_path, work, gateway, engine).deliver(external_id=ISSUE)
    assert _failures(work) == 0

    _with_outcome(monkeypatch, _outcome(NOT_MET))
    _runner(tmp_path, work, gateway, engine).deliver(external_id=ISSUE)
    assert _failures(work) == 1


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        (_outcome(NOT_MET), True),
        (_outcome(CHECKED, checks_failed=True), True),
        (_outcome(CHECKED, SKIPPED), False),
        (_outcome("Unknown: the checks name no tests."), False),
    ],
)
def test_only_not_met_or_a_failing_check_counts(outcome: AttemptOutcome, *, expected: bool) -> None:
    """AC2: the budget rule in isolation."""
    assert ci_budget.counts(outcome) is expected


def test_a_draft_that_opened_nothing_or_turned_ready_counts_as_before() -> None:
    """AC2: an attempt with no pull request still counts; a ready one never does."""
    spared, spent = {ci_budget.COUNTED: False}, {ci_budget.COUNTED: True}
    assert ci_budget.failed("engine failed", pr=None, draft=False, facts={}) is True
    assert ci_budget.failed("opened", pr="7", draft=False, facts={}) is False
    assert ci_budget.failed("opened", pr="7", draft=True, facts=spared) is False
    assert ci_budget.failed("opened", pr="7", draft=True, facts=spent) is True
    assert ci_budget.failed("stopped", pr="7", draft=True, facts=spent) is False
