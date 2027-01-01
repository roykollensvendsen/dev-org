"""A test this machine skipped lets CI decide, instead of reading "not found" (issue #1289).

A named test skipped here (no PostgreSQL, no gitleaks) has no local result,
so its criterion said the test "was not found" and each retry hunted for a
test that existed. The skip and its reason now stand in the evidence line,
and a draft held back only by such tests waits on CI like a claimed one.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import TYPE_CHECKING

from dev_org.core.merge.drafts import ready_on_ci, ready_on_ci_round
from dev_org.model.board.lifecycle import (
    AttemptOutcome,
    CriterionEvidence,
    attempt_outcome,
    criterion_evidence,
)
from dev_org.model.results.junit_results import case_result, junit_result_for

if TYPE_CHECKING:
    import pathlib

    import pytest

_SKIPPED = "no PostgreSQL here"


def _results(reason: str) -> dict[str, str]:
    """The results pytest's JUnit report gives for ``test_store`` skipped with ``reason``."""
    case = ET.Element("testcase", name="test_store")
    ET.SubElement(case, "skipped", message=reason)
    return {case.get("name") or "": case_result(case)}


def _evidence(n: int, named: str, results: dict[str, str], *, changed: bool = True) -> CriterionEvidence:
    return criterion_evidence(
        n,
        "works",
        report_present=True,
        named_test=named,
        junit_present=True,
        test_result=junit_result_for(named.rsplit("::", 1)[-1], results),
        test_changed=changed,
        local_checks_passed=True,
    )


def test_a_skipped_test_says_ci_decides() -> None:
    """AC1: the skip reason from pytest's report stands in the line, never "not found"."""
    line = _evidence(1, "tests/test_db.py::test_store", _results(_SKIPPED))
    assert line.evidence == "Skipped here: `test_store` was skipped: no PostgreSQL here; CI decides."
    assert not line.ticked


def test_a_parametrized_test_skipped_in_every_run_says_ci_decides() -> None:
    """AC1: runs stored as ``name[value]`` that were all skipped keep the skip reason."""
    results = {"test_store[a]": "skipped: no PostgreSQL here", "test_store[b]": "skipped: no PostgreSQL here"}
    line = _evidence(1, "tests/test_db.py::test_store", results)
    assert line.evidence.startswith("Skipped here: `test_store` was skipped: no PostgreSQL here")


def test_a_test_absent_from_the_branch_still_says_not_found() -> None:
    """AC3: a test the results do not name at all is still reported missing."""
    line = _evidence(1, "tests/test_db.py::test_missing", _results(_SKIPPED), changed=False)
    assert line.evidence == "Not met: `test_missing` was not found."


def _skipped_outcome() -> AttemptOutcome:
    return attempt_outcome(
        evidence=(
            _evidence(1, "tests/test_ok.py::test_works", {"test_works": "passed"}),
            _evidence(2, "tests/test_db.py::test_store", _results(_SKIPPED)),
        )
    )


class FakeGitHub:
    """Answers CI's checks per head and records the pull requests turned ready."""

    def __init__(self, checks: dict[str, dict[str, str]]) -> None:
        self.checks = checks
        self.ready: list[str] = []

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        return self.checks.get(sha, {})

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        del pr, body

    def remove_pr_labels(self, pr: str, labels: object) -> None:
        del pr, labels

    def mark_pr_ready(self, pr: str) -> None:
        self.ready.append(pr)


def _wait(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, outcome: AttemptOutcome) -> str:
    monkeypatch.setattr(ready_on_ci_round, "WAITING", ready_on_ci_round.WaitingDrafts(tmp_path / "w.json"))
    criteria = {"1": "tests/test_ok.py::test_works", "2": "tests/test_db.py::test_store"}
    return ready_on_ci_round.draft_reason(
        outcome,
        criteria=criteria,
        failing_tests=[],
        changed=["src/db.py", "tests/test_db.py"],
        where=("1289", "head", "GH-1289"),
    )


def test_a_draft_held_only_by_skipped_tests_waits_on_ci(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """AC2: green local checks with a skipped-here criterion wait on CI, then turn ready on green."""
    assert _wait(monkeypatch, tmp_path, _skipped_outcome()) == ready_on_ci.WAITING_ON_CI
    github = FakeGitHub({"head": {"ci": "success"}})
    events: list[str] = []
    outcomes = ready_on_ci_round.look_round(
        github, lambda kind, _p: events.append(kind), ready_on_ci_round.WAITING
    )
    assert outcomes == {"1289": ready_on_ci.READY}
    assert github.ready == ["1289"]


def test_a_draft_held_by_skipped_tests_stays_draft_on_red_ci(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """AC2: CI failing the skipped test keeps the draft a draft."""
    _wait(monkeypatch, tmp_path, _skipped_outcome())
    github = FakeGitHub({"head": {"ci": "failure"}})
    outcomes = ready_on_ci_round.look_round(github, lambda _k, _p: None, ready_on_ci_round.WAITING)
    assert outcomes == {"1289": ready_on_ci.KEPT_DRAFT}
    assert github.ready == []


def test_a_draft_with_a_missing_test_does_not_wait(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """AC3: a skipped test beside a truly missing one leaves the draft unproven, not waiting on CI (#4675)."""
    outcome = attempt_outcome(
        evidence=(
            _evidence(1, "tests/test_ok.py::test_missing", {}, changed=False),
            _evidence(2, "tests/test_db.py::test_store", _results(_SKIPPED)),
        )
    )
    assert _wait(monkeypatch, tmp_path, outcome) == ready_on_ci.CRITERIA_UNPROVEN
    waiting = ready_on_ci_round.WAITING.get("1289")
    assert waiting is not None
    assert waiting.unproven == ("1",)
