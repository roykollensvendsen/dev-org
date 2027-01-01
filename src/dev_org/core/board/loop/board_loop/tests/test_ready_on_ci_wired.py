"""Drafts waiting on CI turn ready through the loop's own round (issue #1264)."""

from __future__ import annotations

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.merge.drafts import draft_body, ready_on_ci, ready_on_ci_round
from dev_org.model.board.lifecycle import OUTCOME_FAILED, AttemptOutcome, CriterionEvidence

_UNRELATED = "tests/test_other.py::test_flaky"


class FakeGitHub:
    """Answers CI's checks per head and records what the look did."""

    def __init__(self, checks: dict[str, dict[str, str]]) -> None:
        self.checks = checks
        self.ready: list[str] = []
        self.bodies: dict[str, str] = {}

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        return self.checks.get(sha, {})

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        self.bodies[pr] = body

    def remove_pr_labels(self, pr: str, labels: object) -> None:
        del pr, labels

    def mark_pr_ready(self, pr: str) -> None:
        self.ready.append(pr)


def _outcome() -> AttemptOutcome:
    evidence = (CriterionEvidence(n=1, text="works", evidence="Checked: test_works passed"),)
    return AttemptOutcome(kind=OUTCOME_FAILED, evidence=evidence, checks_failed=True)


def _verification(test: str) -> dict[str, object]:
    return {"results": [{"command": "pytest", "passed": False, "tail": [f"FAILED {test} - boom"]}]}


def _keep(test: str, *, pr: str, head: str) -> dict[str, object]:
    return draft_body.kept_facts(
        _verification(test),
        _outcome(),
        {"1": "tests/test_new.py::test_works"},
        ["src/new.py", "tests/test_new.py"],
        (pr, head, "GH-1264"),
    )


def test_unrelated_local_failure_keeps_draft_waiting_on_ci() -> None:
    for pr in [d.pr for d in ready_on_ci_round.WAITING.all()]:
        ready_on_ci_round.WAITING.drop(pr)
    facts = _keep(_UNRELATED, pr="7", head="abc")
    assert facts["draft_reason"] == ready_on_ci.WAITING_ON_CI
    assert [d.pr for d in ready_on_ci_round.WAITING.all()] == ["7"]
    own = _keep("tests/test_new.py::test_works", pr="8", head="def")
    assert own["draft_reason"] == ready_on_ci_round.CHECKS_FAILED
    ready_on_ci_round.WAITING.drop("7")


def test_loop_round_turns_green_draft_ready_and_keeps_red_draft() -> None:
    _keep(_UNRELATED, pr="10", head="green")
    _keep(_UNRELATED, pr="11", head="red")
    github = FakeGitHub({"green": {"ci": "success"}, "red": {"ci": "failure"}})
    events: list[tuple[str, dict[str, object]]] = []

    def record(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))

    loop = BoardLoop(
        fetch=list,
        deliver=lambda _issue: None,
        on_event=record,
        merge_pass=ready_on_ci_round.with_ready_on_ci(None, lambda: github, record),
    )
    loop.run(max_cycles=1, sleep=lambda _s: None)
    assert github.ready == ["10"]
    assert ("delivery.ready_on_ci", {"pr": "10", "head": "green", "local_failures": [_UNRELATED]}) in events
    assert "Failing checks" in github.bodies["11"]
    assert any(kind == "delivery.ci_red" and payload["pr"] == "11" for kind, payload in events)
    assert ready_on_ci_round.WAITING.all() == ()
