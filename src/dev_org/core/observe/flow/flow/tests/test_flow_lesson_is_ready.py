"""A flow lesson is filed ready for the loop to take (issue #1500)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dev_org.core.observe.flow.flow import response as flow_response
from dev_org.core.observe.flow.flow.diagnosis import Diagnosis, Finding
from dev_org.core.observe.flow.flow.rate import DROPPED
from dev_org.core.observe.flow.flow.response import (
    TITLE_MAX,
    FlowResponse,
    expected_files,
    lesson_body,
    lesson_labels,
    lesson_title,
)
from dev_org.core.plan.groom.decisions_carried import decisions_reasons
from dev_org.model.board.board import BoardIssue, slice_reasons
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL, READY_LABEL
from dev_org.model.slices.slice_parser import TITLE_MAX as GRAMMAR_TITLE_MAX
from dev_org.model.slices.slice_parser import parse_issue

NOW = datetime(2026, 12, 18, 4, 50, tzinfo=UTC)
LONG_TEST = "tests/test_a_very_long_module_name_for_views.py::test_views_leave_no_server_behind_at_all"

#: Every finding kind the flow diagnosis writes, with a summary as long as it gets.
KINDS = {
    "same-test-fails": f"{LONG_TEST} failed on 12 issues; run it on main",
    "engine-stops-early": "14 attempts ended unfinished well under the engine's 40 minutes",
    "model-calls-fail": "9 attempts ended unfinished on a failed model call: engy/glm-5.2, rate limited",
    "ran-out-of-time": "9 attempts ran to the engine's time",
    "repicked-with-ready-pr": "issue #1478 picked again with a ready PR",
    "guard-ended-delivery": "11 deliveries ended on a guard refusal",
    "lanes-idle": "lanes idle: 40 picks found no place, 12 restart waits",
    "merge-conflict-at-head": "PR #1187 in conflict at the head of the merge queue; green PR #1597 waited",
    "merge-red-past-limit": "PR #1580 stayed red for 75 minutes while ready: required checks failed",
    "merge-ready-passed-over": "PR #1597 was ready but passed over for 45 minutes: green",
    "merge-hold-put-back": "PR #1590's hold label was put back after its owner removed it",
    "criteria-not-met": "7 attempts ended with criteria the verdict left not met",
    "criteria-not-wired-into-the-real-flow-anywhere": (
        "3 attempts ended with criteria the verdict left not wired into the real flow anywhere"
    ),
    "a-kind-not-known-yet": "a cause nobody named yet, with a summary that runs well past sixty characters",
}


def _finding(kind: str) -> Finding:
    return Finding(kind, KINDS[kind], (1478,), ("a-1", "a-2"), {"test": LONG_TEST})


def _diagnosis(*findings: Finding) -> Diagnosis:
    return Diagnosis(NOW - timedelta(hours=3), NOW, {"draft": 2}, (), findings)


class _Board:
    def __init__(self) -> None:
        self.created: list[BoardIssue] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        assert milestone is None
        number = str(1500 + len(self.created) + 1)
        self.created.append(BoardIssue(external_id=number, title=title, labels=frozenset(labels), body=body))
        return number

    def add_issue_comment(self, external_id: str, body: str) -> None:
        raise AssertionError(external_id + body)


def _ready_check(issue: BoardIssue) -> list[str]:
    """What ``dev-org ready-check`` reports missing, judged on the same facts."""
    return slice_reasons(issue, []) + decisions_reasons(issue.body, [])


def _filed(kind: str, monkeypatch: pytest.MonkeyPatch) -> BoardIssue:
    """The issue FlowResponse files when a merge-rate fall shows one finding of ``kind``."""
    monkeypatch.setattr(flow_response, "diagnose", lambda *_a, **_k: _diagnosis(_finding(kind)))
    board = _Board()
    response = FlowResponse(read=list, board=board, investigate=lambda _prompt: None)
    response.on_event(DROPPED, {}, NOW)
    (created,) = board.created
    return created


def test_a_filed_lesson_passes_the_ready_check(monkeypatch: pytest.MonkeyPatch) -> None:
    issue = _filed("engine-stops-early", monkeypatch)
    assert {"ready", "type:delivery", "prio:1", "engine:claude-code"} <= issue.labels
    assert "## Depends on\n\n- nothing\n" in issue.body
    assert _ready_check(issue) == []
    assert parse_issue(issue.body).depends_on == ()
    assert len(issue.title) <= TITLE_MAX


@pytest.mark.parametrize("kind", [kind for kind in sorted(KINDS) if kind.startswith("merge-")])
def test_a_filed_merge_side_lesson_is_ready(kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    issue = _filed(kind, monkeypatch)
    assert READY_LABEL in issue.labels
    assert NEEDS_HUMAN_LABEL not in issue.labels
    assert _ready_check(issue) == []


def test_the_title_limit_is_the_grammars() -> None:
    assert TITLE_MAX == GRAMMAR_TITLE_MAX


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_every_kind_with_files_is_ready(kind: str) -> None:
    finding = _finding(kind)
    if expected_files(finding):
        issue = BoardIssue(
            external_id="1501",
            title=lesson_title(finding),
            labels=frozenset(lesson_labels(finding)),
            body=lesson_body(finding, _diagnosis(finding)),
        )
        assert _ready_check(issue) == [], kind


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_every_lesson_title_fits_sixty_characters(kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    title = _filed(kind, monkeypatch).title
    assert title.startswith("Lesson: ")
    assert len(title) <= TITLE_MAX, title
