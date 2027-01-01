"""A draft kept for the retry turns ready when CI on its head is green (issue #1401).

On 17 December PR #1379 (issue #1373) was kept as a draft for the retry
because its local run failed under the machine's load. CI passed every check
on the same head, yet nothing turned it ready until the supervisor did by
hand: such a draft never entered the ready-on-CI register.
"""

from __future__ import annotations

from dev_org.core.merge.drafts import draft_body, ready_on_ci, ready_on_ci_round
from dev_org.model.board.lifecycle import OUTCOME_FAILED, AttemptOutcome, CriterionEvidence

_FAILED = {"command": "pytest", "passed": False, "tail": ["FAILED tests/test_new.py::test_works - timeout"]}


class FakeGitHub:
    """Answers CI's checks per head and records bodies, events and ready pull requests."""

    def __init__(self, checks: dict[str, dict[str, str]]) -> None:
        self.checks = checks
        self.ready: list[str] = []
        self.bodies: dict[str, str] = {}

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        return self.checks.get(sha, {})

    def pr_head(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "open", "merged": False, "head": "abc"}

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        self.bodies[pr] = body

    def remove_pr_labels(self, pr: str, labels: object) -> None:
        del pr, labels

    def mark_pr_ready(self, pr: str) -> None:
        self.ready.append(pr)


def _kept_for_retry(pr: str, changed: list[str] | None = None) -> str:
    """Keep a failed draft whose local run failed on a test inside its own change; return its reason."""
    evidence = (CriterionEvidence(n=1, text="works", evidence="Not checked: the checks failed."),)
    outcome = AttemptOutcome(kind=OUTCOME_FAILED, evidence=evidence, checks_failed=True)
    facts = draft_body.kept_facts(
        {"results": [_FAILED]},
        outcome,
        {"1": "tests/test_new.py::test_works"},
        changed if changed is not None else ["src/new.py", "tests/test_new.py"],
        (pr, "abc", "GH-1401"),
    )
    return str(facts["draft_reason"])


def _look(github: FakeGitHub) -> tuple[dict[str, str], list[str]]:
    events: list[str] = []

    def record(name: str, payload: dict[str, object]) -> None:
        del payload
        events.append(name)

    outcomes = ready_on_ci_round.look_round(github, record)
    return outcomes, events


def test_a_draft_kept_for_retry_is_registered_for_ready_on_ci() -> None:
    """AC1: a failed draft kept for the retry is remembered like a draft waiting on CI."""
    reason = _kept_for_retry("1379")
    assert reason == ready_on_ci_round.CHECKS_FAILED
    waiting = ready_on_ci_round.WAITING.get("1379")
    assert waiting is not None
    assert waiting.head == "abc"
    assert waiting.closing_line == "Closes #1401"


def test_a_workflow_change_kept_for_retry_is_not_registered() -> None:
    """AC1: CI never judges a change to its own workflow, so such a draft is not remembered."""
    _kept_for_retry("1380", changed=[".github/workflows/ci.yml"])
    assert ready_on_ci_round.WAITING.get("1380") is None


def test_green_ci_turns_a_kept_draft_ready() -> None:
    """AC2: CI passing every check on the head turns the kept draft ready, with CI as the evidence."""
    _kept_for_retry("1379")
    github = FakeGitHub({"abc": {"test": "success", "lint": "success"}})
    outcomes, events = _look(github)
    assert outcomes["1379"] == ready_on_ci.READY
    assert github.ready == ["1379"]
    assert "checked by CI on abc" in github.bodies["1379"]
    assert ready_on_ci.READY_EVENT in events
    assert ready_on_ci_round.WAITING.get("1379") is None


def test_red_ci_hands_a_kept_draft_back() -> None:
    """AC3: CI failing on the head keeps it a draft and hands the failing checks to the retry."""
    _kept_for_retry("1379")
    github = FakeGitHub({"abc": {"test": "failure", "lint": "success"}})
    outcomes, events = _look(github)
    assert outcomes["1379"] == ready_on_ci.KEPT_DRAFT
    assert github.ready == []
    assert ready_on_ci_round.RED_EVENT in events
    assert ready_on_ci_round.WAITING.red("1379") == ["test"]
    assert ready_on_ci_round.WAITING.get("1379") is None
