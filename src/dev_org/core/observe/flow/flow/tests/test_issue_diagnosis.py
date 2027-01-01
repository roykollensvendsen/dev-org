"""An issue that fails three times gets its own diagnosis (issue #1152)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING

from dev_org.core.delivery.failures.issue_diagnosis import DIAGNOSED, MARKER, IssueDiagnosis, due
from dev_org.core.observe.flow.flow.diagnosis import Diagnosis, Finding
from dev_org.entries.commands.flow import flow_lessons
from dev_org.model.slices.slice_parser import TITLE_MAX

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_T0 = datetime(2026, 12, 16, 8, 0, tzinfo=UTC)


def _ended(issue: int, n: int, *, ready: bool = False, reason: str = "") -> dict[str, object]:
    at = _T0 + timedelta(minutes=30 * n)
    return {
        "event_type": "delivery.ended",
        "task_id": f"t-GH-{issue}",
        "attempt_id": f"a-{issue}-{n}",
        "external_id": str(issue),
        "occurred_at": at.isoformat(),
        "payload": {"pr_opened": ready, "draft": False, "partial": False, "reason": reason},
    }


def _attempt(issue: int, n: int, *, ready: bool = False, reason: str = "") -> list[dict[str, object]]:
    """One attempt that ran 15 minutes: neither an early stop nor out of time."""
    end = _ended(issue, n, ready=ready, reason=reason)
    start = _T0 + timedelta(minutes=30 * n - 15)
    began = {"event_type": "delivery.started", "task_id": f"t-GH-{issue}", "attempt_id": end["attempt_id"]}
    return [began | {"occurred_at": start.isoformat()}, end]


class _Board:
    def __init__(self, lessons: list[dict[str, object]] | None = None) -> None:
        self.lessons = lessons or []
        self.comments: list[tuple[str, str]] = []
        self.created: list[dict[str, str | tuple[str, ...]]] = []
        self.labels: list[tuple[str, str]] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return self.lessons

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del milestone
        self.created.append({"title": title, "body": body, "labels": labels})
        return str(2000 + len(self.created))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.append((external_id, label))


def _run(records: list[dict[str, object]], board: _Board) -> IssueDiagnosis:
    def emit(kind: str, payload: dict[str, object]) -> None:
        records.append({"event_type": kind, "occurred_at": _T0.isoformat(), "payload": payload})

    return IssueDiagnosis(read=lambda: records, board=board, emit=emit)


def test_third_failed_attempt_starts_the_diagnosis_once() -> None:
    records = [_ended(1040, 1), _ended(1040, 2)]
    board = _Board()
    watcher = _run(records, board)
    assert watcher.after_delivery(1040) is None
    records.append(_ended(1040, 3))
    assert watcher.after_delivery(1040) is not None
    assert [c[0] for c in board.comments] == ["1040"]
    assert MARKER in board.comments[0][1]
    assert any(r["event_type"] == DIAGNOSED for r in records)
    records.append(_ended(1040, 4))
    assert watcher.after_delivery(1040) is None
    fresh = _run(records, board)  # a restarted loop reads the answer from the trace
    assert fresh.after_delivery(1040) is None
    assert len(board.comments) == 1


def test_a_ready_end_resets_the_streak() -> None:
    records = [_ended(7, 1), _ended(7, 2), _ended(7, 3, ready=True), _ended(7, 4)]
    assert due(records, 7) is None


def test_a_found_cause_is_commented_with_evidence_and_filed_as_a_lesson() -> None:
    reason = "the credential guard refused the command"
    records = [r for n in (1, 2, 3) for r in _attempt(1040, n, reason=reason)]
    board = _Board()
    result = _run(records, board).after_delivery(1040)
    assert result is not None
    assert not result.split
    assert "guard-ended-delivery" in result.filed
    assert "guard-ended-delivery" in board.comments[0][1]
    assert "```json" in board.comments[0][1]
    assert board.created[0]["labels"][0] == "prio:1"
    assert board.labels == []


def test_a_cause_already_open_as_a_lesson_is_not_filed_again() -> None:
    reason = "the credential guard refused the command"
    records = [r for n in (1, 2, 3) for r in _attempt(1040, n, reason=reason)]
    lesson: dict[str, object] = {
        "number": "1500",
        "body": "<!-- dev-org:flow-lesson kind=guard-ended-delivery -->",
    }
    board = _Board([lesson])
    result = _run(records, board).after_delivery(1040)
    assert result is not None
    assert result.filed == {}
    assert board.created == []


def test_an_unexplained_failure_is_marked_for_a_split() -> None:
    records = [r for n in (1, 2, 3) for r in _attempt(1040, n)]
    board = _Board()
    result = _run(records, board).after_delivery(1040)
    assert result is not None
    assert result.split
    assert board.labels == [("1040", "needs:split")]
    assert "named no cause" in board.comments[0][1]
    assert board.created == []


def test_the_loop_diagnoses_after_the_third_failed_delivery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    trace = tmp_path / "follow.jsonl"
    board = _Board()
    monkeypatch.setattr(flow_lessons, "last_words", lambda _path, _issues: {})
    events: list[tuple[str, dict[str, object]]] = []
    count = iter(range(1, 10))

    def deliver(issue: SimpleNamespace) -> str:
        with trace.open("a", encoding="utf-8") as out:
            for record in _attempt(int(issue.external_id), next(count)):
                out.write(json.dumps(record) + "\n")
        return "draft"

    run = flow_lessons.diagnosing_deliver(
        deliver,
        lambda k, p: events.append((k, p)),
        "o/r",
        trace,
        flow_lessons.FlowLessonParts(lambda _repo: board),
    )
    issue = SimpleNamespace(external_id="1040")
    assert [run(issue) for _ in range(3)] == ["draft"] * 3
    assert [c[0] for c in board.comments] == ["1040"]
    assert board.labels == [("1040", "needs:split")]
    assert [k for k, _ in events] == [DIAGNOSED]


def test_a_lesson_title_fits_the_slice_limit() -> None:
    """#2082 was filed with a 70-character title, so it waited for a person to split it."""
    summary = "1 attempts ended unfinished well under the engine's 22 minutes, and then some more words"
    finding = Finding("a-kind-with-no-fixed-title", summary, (1698,), ("a-1",), {})
    diagnosis = Diagnosis(since=_T0, until=_T0, ends={}, steps=(), findings=(finding,))
    board = _Board()
    _run([], board)._act(1698, diagnosis, 3)  # noqa: SLF001 - the one step that files the lesson
    title = str(board.created[0]["title"])
    assert title.startswith("Lesson: ")
    assert len(title) <= TITLE_MAX
