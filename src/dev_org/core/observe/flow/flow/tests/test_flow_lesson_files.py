"""A lesson issue names its files so the loop can take it (issue #1423)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dev_org.core.observe.flow.flow import response as flow_response
from dev_org.core.observe.flow.flow.diagnosis import Diagnosis, Finding
from dev_org.core.observe.flow.flow.rate import DROPPED
from dev_org.core.observe.flow.flow.response import (
    LESSON_LABELS,
    FlowResponse,
    already_met,
    expected_files,
    lesson_body,
    lesson_labels,
)
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL, READY_LABEL

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
TEST = "tests/test_tmux_views.py::test_views_leave_no_server"


def _finding(kind: str, evidence: dict[str, object] | None = None) -> Finding:
    return Finding(kind, f"{kind} seen", (501,), ("a-1",), evidence or {})


def _diagnosis(*findings: Finding) -> Diagnosis:
    return Diagnosis(NOW - timedelta(hours=3), NOW, {"draft": 1}, (), findings)


def _files_in(body: str) -> list[str]:
    section = body.split("## Expected files", 1)[1]
    return [line[2:] for line in section.splitlines() if line.startswith("- ")]


KNOWN = {
    "same-test-fails": ["tests/test_tmux_views.py"],
    "engine-stops-early": [
        "src/dev_org/adapters/agents/stop_guard.py",
        "src/dev_org/adapters/agents/tests/test_stop_guard.py",
    ],
    "ran-out-of-time": ["src/dev_org/core/board/loop/limits.py", "tests/test_limits.py"],
    "repicked-with-ready-pr": [
        "src/dev_org/core/merge/drafts/ready_pr_guard.py",
        "tests/test_ready_pr_never_repicked.py",
    ],
    "guard-ended-delivery": [
        "src/dev_org/adapters/agents/credential_guard.py",
        "src/dev_org/adapters/agents/tests/test_guard_refusal_continues.py",
    ],
    "lanes-idle": ["src/dev_org/core/board/loop/limits.py", "tests/test_limits.py"],
    "merge-conflict-at-head": [
        "src/dev_org/core/merge/steps/merge/conflict_pass.py",
        "src/dev_org/core/merge/steps/merge/arm_every.py",
        "src/dev_org/core/merge/steps/merge/tests/test_merge_pass_no_head_of_line.py",
    ],
    "merge-red-past-limit": ["src/dev_org/core/merge/ci/red_pr_sweep.py", "tests/test_red_pr_sweep.py"],
    "merge-ready-passed-over": [
        "src/dev_org/core/merge/steps/merge/arm_every.py",
        "src/dev_org/core/merge/steps/merge/tests/test_merge_arm_every.py",
    ],
    "merge-hold-put-back": ["src/dev_org/core/merge/gate/ci_hold.py", "tests/test_ci_hold_release.py"],
}

ROOT = Path(__file__).resolve().parents[7]

MERGE_KINDS = (
    "merge-conflict-at-head",
    "merge-red-past-limit",
    "merge-ready-passed-over",
    "merge-hold-put-back",
)

#: The titled kinds with no fixed files, each with the reason why.
NO_FIXED_FILES = {
    "same-test-fails": "the file is the failing test's own, read from the evidence",
    "model-calls-fail": "the cause is the provider's, so the files depend on the model and failure named",
    "step-fails": "any dev-org step can fail, so the files depend on the step the evidence names",
}


@pytest.mark.parametrize("kind", MERGE_KINDS)
def test_a_merge_side_lesson_names_a_source_and_a_test_file_that_exist(kind: str) -> None:
    files = expected_files(_finding(kind))
    assert any(path.startswith("src/") and "/tests/" not in path for path in files)
    assert any(path.startswith("tests/") or "/tests/" in path for path in files)
    assert [path for path in files if not (ROOT / path).is_file()] == []


def test_every_titled_kind_names_files_or_has_a_written_reason() -> None:
    without = {kind for kind in flow_response.LESSON_TITLES if not expected_files(_finding(kind))}
    assert without == set(NO_FIXED_FILES), "add the kind's files, or a written reason to NO_FIXED_FILES"
    assert all(reason.strip() for reason in NO_FIXED_FILES.values())


@pytest.mark.parametrize("kind", sorted(KNOWN))
def test_every_lesson_kind_names_its_expected_files(kind: str) -> None:
    finding = _finding(kind, {"test": TEST})
    body = lesson_body(finding, _diagnosis(finding))
    assert _files_in(body) == KNOWN[kind]
    assert lesson_labels(finding) == LESSON_LABELS


def test_ran_out_of_time_names_the_engine_time_limit() -> None:
    assert "src/dev_org/core/board/loop/limits.py" in expected_files(_finding("ran-out-of-time"))


def test_a_kind_with_no_known_files_waits_for_the_operator() -> None:
    finding = _finding("criteria-not-met")
    body = lesson_body(finding, _diagnosis(finding))
    assert "Unknown: dev-org knows no files for the lesson kind `criteria-not-met`" in body
    labels = lesson_labels(finding)
    assert NEEDS_HUMAN_LABEL in labels
    assert READY_LABEL not in labels


def test_same_test_fails_without_a_test_name_waits_for_the_operator() -> None:
    finding = _finding("same-test-fails", {})
    assert expected_files(finding) == ()
    assert READY_LABEL not in lesson_labels(finding)


def _merged(at: datetime, files: list[str]) -> dict[str, object]:
    return {"event_type": "pr.merged", "occurred_at": at.isoformat(), "payload": {"pr": 7, "files": files}}


def _ended(at: datetime, attempt: str = "a-1") -> dict[str, object]:
    return {
        "event_type": "delivery.ended",
        "occurred_at": at.isoformat(),
        "attempt_id": attempt,
        "task_id": "t-GH-501",
    }


def test_a_lesson_fixed_with_no_repeat_after_is_already_met() -> None:
    finding = _finding("ran-out-of-time")
    window = [
        _ended(NOW - timedelta(hours=2)),
        _merged(NOW - timedelta(hours=1), ["src/dev_org/core/board/loop/limits.py"]),
    ]
    assert already_met(finding, window)


def test_a_repeat_after_the_fix_keeps_the_lesson() -> None:
    finding = _finding("ran-out-of-time")
    window = [
        _merged(NOW - timedelta(hours=1), ["src/dev_org/core/board/loop/limits.py"]),
        _ended(NOW - timedelta(minutes=5)),
    ]
    assert not already_met(finding, window)


def test_a_merge_of_other_files_is_no_fix() -> None:
    finding = _finding("ran-out-of-time")
    assert not already_met(finding, [_merged(NOW - timedelta(hours=1), ["README.md"])])


class _Board:
    def __init__(self) -> None:
        self.created: list[tuple[str, tuple[str, ...]]] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del body, milestone
        self.created.append((title, labels))
        return str(3000 + len(self.created))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id, body


def test_a_met_lesson_is_not_filed_and_an_unknown_one_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    met, unknown = _finding("ran-out-of-time"), _finding("criteria-not-met")
    monkeypatch.setattr(flow_response, "diagnose", lambda *_a, **_k: _diagnosis(met, unknown))
    window = [
        _ended(NOW - timedelta(hours=2)),
        _merged(NOW - timedelta(hours=1), ["src/dev_org/core/board/loop/limits.py"]),
    ]
    board = _Board()
    response = FlowResponse(read=lambda: window, board=board, investigate=lambda _prompt: None)
    result = response.on_event(DROPPED, {}, NOW)
    assert result is not None
    assert list(result.filed) == ["criteria-not-met"]
    assert NEEDS_HUMAN_LABEL in board.created[0][1]
