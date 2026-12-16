"""A merge-rate fall files its own lesson issues (issue #1149)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.commands import flow_lessons
from dev_org.core.flow_rate import DROPPED, RECOVERED
from dev_org.core.flow_response import LESSON_LABELS, FlowResponse, open_lessons

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
TEST = "tests/test_tmux_views.py::test_views_leave_no_server"


class _Board:
    """A board double: open issues, created issues and comments, all in memory."""

    def __init__(self) -> None:
        self.issues: list[dict[str, object]] = []
        self.comments: list[tuple[str, str]] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return list(self.issues)

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        number = str(2000 + len(self.issues))
        self.issues.append({"external_id": number, "title": title, "body": body, "labels": labels})
        del milestone
        return number

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


def _attempt(issue: int, start: datetime, reason: str) -> list[dict[str, object]]:
    attempt = f"a-t-GH-{issue}-{int(start.timestamp())}"
    base = {"task_id": f"t-GH-{issue}", "attempt_id": attempt}
    payload = {"issue": f"GH-{issue}", "pr_opened": True, "draft": True, "reason": reason, "pr": "9"}
    return [
        {**base, "event_type": "session.started", "occurred_at": start.isoformat(), "payload": {}},
        {
            **base,
            "event_type": "delivery.ended",
            "occurred_at": (start + timedelta(minutes=15)).isoformat(),
            "payload": payload,
        },
    ]


def _fall(at: datetime, reason: str) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for issue, offset in ((501, 90), (502, 80), (503, 70)):
        records += _attempt(issue, at - timedelta(minutes=offset), reason)
    return records


def _response(records: list[dict[str, object]], board: _Board, started: list[str]) -> FlowResponse:
    return FlowResponse(read=lambda: records, board=board, investigate=started.append)


def test_a_fall_files_one_lesson_per_new_kind() -> None:
    board, started = _Board(), list[str]()
    records = _fall(NOW, f"checks failed: FAILED {TEST}")
    result = _response(records, board, started).on_event(DROPPED, {}, NOW)
    assert result is not None
    assert list(result.filed) == ["same-test-fails"]
    (issue,) = board.issues
    assert issue["labels"] == LESSON_LABELS
    body = str(issue["body"])
    assert TEST in body
    assert body.count("- [ ] ") <= 3
    assert open_lessons(board.issues) == {"same-test-fails": result.filed["same-test-fails"]}
    assert not started  # one kind covers every draft: nothing to investigate


def test_a_second_fall_comments_on_the_open_lesson() -> None:
    board, started = _Board(), list[str]()
    first = _fall(NOW, f"checks failed: FAILED {TEST}")
    later = NOW + timedelta(hours=5)
    records = first + _fall(later, f"checks failed: FAILED {TEST}")
    response = _response(records, board, started)
    response.on_event(DROPPED, {}, NOW)
    second = response.on_event(DROPPED, {}, later)
    assert second is not None
    assert not second.filed
    assert second.commented == {"same-test-fails": str(board.issues[0]["external_id"])}
    assert len(board.issues) == 1
    assert [number for number, _ in board.comments] == [str(board.issues[0]["external_id"])]


def test_a_fall_with_an_open_and_a_new_kind_files_only_the_new_one() -> None:
    board, started = _Board(), list[str]()
    board.issues.append({"external_id": "1990", "body": "<!-- dev-org:flow-lesson kind=same-test-fails -->"})
    records = _fall(NOW, f"checks failed: FAILED {TEST}; the credential guard refused a command")
    result = _response(records, board, started).on_event(DROPPED, {}, NOW)
    assert result is not None
    assert result.commented == {"same-test-fails": "1990"}
    assert list(result.filed) == ["guard-ended-delivery"]
    assert len(board.issues) == 2
    assert [number for number, _ in board.comments] == ["1990"]


def test_an_unexplained_fall_starts_one_investigation() -> None:
    board, started = _Board(), list[str]()
    records = _fall(NOW, "Issue is only partly done")
    response = _response(records, board, started)
    result = response.on_event(DROPPED, {}, NOW)
    assert result is not None
    assert result.investigated
    assert not board.issues
    response.on_event(DROPPED, {}, NOW)  # the same fall again: no second session
    assert len(started) == 1
    assert "flow-diagnosis" in started[0]
    assert "a-t-GH-501" in started[0]  # the window's records travel with the brief


def test_a_fall_investigates_once_until_the_rate_recovers() -> None:
    board, started = _Board(), list[str]()
    records = _fall(NOW, "Issue is only partly done")
    response = _response(records, board, started)
    response.on_event(DROPPED, {}, NOW)
    response.on_event(DROPPED, {}, NOW + timedelta(minutes=10))  # the same fall, a later report
    assert len(started) == 1
    response.on_event(RECOVERED, {}, NOW + timedelta(minutes=20))
    response.on_event(DROPPED, {}, NOW + timedelta(minutes=30))  # a new fall
    assert len(started) == 2


def test_other_events_are_ignored() -> None:
    board, started = _Board(), list[str]()
    assert _response([], board, started).on_event(RECOVERED, {}, NOW) is None
    assert not board.issues
    assert not started


def test_the_loop_sink_answers_a_fall_and_never_fails_the_loop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[str] = []
    board, started = _Board(), list[str]()
    records = _fall(NOW, "Issue is only partly done")
    monkeypatch.setattr(flow_lessons, "_response", lambda _repo, _trace: _response(records, board, started))
    sink = flow_lessons.responding_sink(lambda kind, _payload: seen.append(kind), "o/r", tmp_path / "t")
    sink("loop.cycle", {})
    assert not started
    monkeypatch.setattr(flow_lessons, "datetime", type("_Clock", (), {"now": staticmethod(lambda _tz: NOW)}))
    sink(DROPPED, {})
    assert len(started) == 1
    monkeypatch.setattr(
        flow_lessons, "_response", lambda _repo, _trace: (_ for _ in ()).throw(RuntimeError("no key"))
    )
    flow_lessons.responding_sink(lambda kind, _payload: seen.append(kind), "o/r", tmp_path / "t")(DROPPED, {})
    assert seen[-1] == "flow.response_failed"
