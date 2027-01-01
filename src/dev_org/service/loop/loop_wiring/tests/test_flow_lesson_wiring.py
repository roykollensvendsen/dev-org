"""The flow watch's lesson decision is filed on the board through its contract (issue #3964)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.service.loop.loop_wiring.flow_lesson import file_lesson

if TYPE_CHECKING:
    from collections.abc import Callable

Events = list[tuple[str, dict[str, object]]]


class _Board:
    """A board double offering the lesson contract, recording each write."""

    def __init__(self, fail: Exception | None = None) -> None:
        self.created: list[dict[str, object]] = []
        self.comments: list[tuple[str, str]] = []
        self.fail = fail

    def itself(self) -> _Board:
        return self

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        del label
        return []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del milestone
        if self.fail is not None:
            raise self.fail
        self.created.append({"title": title, "body": body, "labels": labels})
        return "4100"

    def add_issue_comment(self, external_id: str, body: str) -> None:
        if self.fail is not None:
            raise self.fail
        self.comments.append((external_id, body))


def _recorder() -> tuple[Events, Callable[[str, dict[str, object]], None]]:
    events: Events = []
    return events, lambda kind, payload: events.append((kind, payload))


def test_the_watch_files_a_lesson_through_the_gateway() -> None:
    board = _Board()
    events, record = _recorder()
    decision = {"action": "file", "title": "Lesson: idle on #12", "body": "why", "subject": "#12"}
    file_lesson(decision, lambda: board, record)
    assert len(board.created) == 1
    assert "prio:1" in str(board.created[0]["labels"])
    assert events == [
        ("flow.lesson_filed", {"rule": "idle-unexplained", "subject": "#12", "issue": "issue #4100"})
    ]


def test_the_watch_comments_on_the_open_lesson() -> None:
    board = _Board()
    events, record = _recorder()
    file_lesson({"action": "comment", "issue": "#4100", "body": "again"}, lambda: board, record)
    assert board.comments == [("4100", "again")]
    assert not board.created
    assert [kind for kind, _ in events] == ["flow.lesson_commented"]
    assert events[0][1]["issue"] == "issue #4100"


def test_a_failed_filing_never_stops_the_loop() -> None:
    for error in (TimeoutError("timed out"), RuntimeError("403 refused")):
        events, record = _recorder()
        file_lesson({"action": "file", "title": "t", "body": "b"}, _Board(error).itself, record)
        assert [kind for kind, _ in events] == ["flow.lesson_failed"]
        assert str(error) in str(events[0][1]["error"])


def test_a_board_without_the_contract_is_recorded_as_a_failure() -> None:
    events, record = _recorder()
    file_lesson({"action": "file", "title": "t", "body": "b"}, object, record)
    assert [kind for kind, _ in events] == ["flow.lesson_failed"]
