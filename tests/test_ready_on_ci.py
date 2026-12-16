"""A draft that only the local run failed turns ready on a green CI (issue #1199)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core import ready_on_ci
from dev_org.core.draft_promote import DRAFT_LABELS
from dev_org.core.ready_on_ci import WAITING_ON_CI, WaitingDraft, look, waiting_reason

if TYPE_CHECKING:
    from collections.abc import Callable


class FakeGitHub:
    """A fake gateway: CI's checks per head, and the pull request's state."""

    def __init__(self, checks: dict[str, str]) -> None:
        self.checks = checks
        self.body = "draft text"
        self.labels = set(DRAFT_LABELS)
        self.draft = True
        self.touched: set[str] = set()

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        return self.checks if sha == "abc123" else {}

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        self.touched.add(pr)
        self.body = body

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        self.touched.add(pr)
        self.labels -= set(labels)

    def mark_pr_ready(self, pr: str) -> None:
        self.touched.add(pr)
        self.draft = False


def _draft() -> WaitingDraft:
    return WaitingDraft(
        pr="1300",
        head="abc123",
        criteria={"1": "tests/test_x.py::test_one", "2": "tests/test_x.py::test_two"},
        closing_line="Closes #1199",
        local_failures=("tests/test_other.py::test_flaky",),
    )


def _events() -> tuple[list[tuple[str, dict[str, object]]], Callable[[str, dict[str, object]], None]]:
    events: list[tuple[str, dict[str, object]]] = []
    return events, lambda kind, data: events.append((kind, data))


def test_proven_draft_with_red_local_run_waits_on_ci() -> None:
    reason = waiting_reason(
        criteria={"1": "tests/test_x.py::test_one"}, local_run_passed=False, changed_files=("src/a.py",)
    )
    assert reason == WAITING_ON_CI


def test_green_ci_turns_the_draft_ready() -> None:
    gh = FakeGitHub({"lint": "success", "tests": "success"})
    events, emit = _events()
    assert look(gh, _draft(), emit) == ready_on_ci.READY
    assert not gh.draft
    assert not gh.labels
    assert gh.touched == {"1300"}
    assert "Closes #1199" in gh.body
    assert "checked by CI on abc123" in gh.body
    assert events == [
        (
            "delivery.ready_on_ci",
            {"pr": "1300", "head": "abc123", "local_failures": ["tests/test_other.py::test_flaky"]},
        )
    ]


def test_running_ci_keeps_waiting() -> None:
    gh = FakeGitHub({"lint": "success", "tests": "in_progress"})
    events, emit = _events()
    assert look(gh, _draft(), emit) == ready_on_ci.WAITING
    assert gh.draft
    assert events == []


def test_red_ci_keeps_the_draft_and_names_failing_checks() -> None:
    gh = FakeGitHub({"lint": "success", "tests": "failure"})
    events, emit = _events()
    assert look(gh, _draft(), emit) == ready_on_ci.KEPT_DRAFT
    assert gh.draft
    assert gh.labels == set(DRAFT_LABELS)
    assert "- tests" in gh.body
    assert events[0][0] == "delivery.ci_red"


def test_unproven_criterion_is_left_alone() -> None:
    reason = waiting_reason(
        criteria={"1": "tests/test_x.py::test_one", "2": None}, local_run_passed=False, changed_files=()
    )
    assert reason is None


def test_workflow_change_never_waits_on_ci() -> None:
    reason = waiting_reason(
        criteria={"1": "tests/test_x.py::test_one"},
        local_run_passed=False,
        changed_files=(".github/workflows/ci.yml",),
    )
    assert reason is None


def test_green_local_run_needs_no_wait() -> None:
    assert waiting_reason(criteria={"1": "t"}, local_run_passed=True, changed_files=()) is None


def test_look_all_judges_each_draft_once() -> None:
    gh = FakeGitHub({"tests": "success"})
    _, emit = _events()
    assert ready_on_ci.look_all(gh, (_draft(),), emit) == {"1300": ready_on_ci.READY}
