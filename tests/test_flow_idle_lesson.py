"""An idle spell no relief rule explains files one lesson issue (issue #3637)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.commands.flow_lessons import idle_lesson_sink
from dev_org.core.flow.idle_lesson import IdleLesson
from dev_org.core.stall.idle import IdleWatch

T0 = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)


class _Board:
    def __init__(self, issues: list[dict[str, object]] | None = None) -> None:
        self.issues = issues or []
        self.created: list[dict[str, object]] = []
        self.comments: list[tuple[str, str]] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return self.issues

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        self.created.append({"title": title, "body": body, "labels": labels, "milestone": milestone})
        return str(900 + len(self.created))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


def _run_watch(lesson: IdleLesson, passes: list[float], *, relief: bool = False) -> None:
    """Feed the real idle watch's events for passes at the given minutes into the lesson."""
    watch = IdleWatch()
    for minute in passes:
        now = T0 + timedelta(minutes=minute)
        events = watch.note("loop.skipped", {"external_id": "GH-12", "reason": "waits on #7"})
        if relief and minute >= 20:
            events += watch.note("backlog.blocker_ready", {"external_id": "GH-7", "ready_check": "passed"})
        events += watch.pass_ended(now.timestamp(), free_lanes=2, ready={"GH-12"})
        for kind, payload in events:
            lesson.on_event(kind, payload, now)
        lesson.on_event("loop.skipped", {}, now)


def test_unexplained_spell_files_one_prio1_lesson_with_evidence() -> None:
    board = _Board()
    lesson = IdleLesson(board=board)
    _run_watch(lesson, [0, 5, 10, 16, 20, 25, 31, 35, 40, 50])
    assert len(board.created) == 1
    issue = board.created[0]
    assert "prio:1" in str(issue["labels"])
    body = str(issue["body"])
    assert "Spell started: 2026-12-24T09:00:00+00:00" in body
    assert "Free lanes: 2" in body
    assert "Waiting issues: GH-12" in body
    assert '"event_type": "flow.idle"' in body
    assert "#7" in str(issue["title"])
    assert board.comments == []


def test_open_lesson_for_same_item_gets_a_comment_not_a_second_issue() -> None:
    board = _Board()
    first = IdleLesson(board=board)
    _run_watch(first, [0, 16, 35])
    board.issues = [{"number": "901", "body": board.created[0]["body"]}]
    second = IdleLesson(board=board)
    _run_watch(second, [0, 16, 35, 40])
    assert len(board.created) == 1
    assert len(board.comments) == 1
    number, comment = board.comments[0]
    assert number == "901"
    assert '"event_type": "flow.idle"' in comment


def test_relieved_or_short_spell_files_nothing() -> None:
    board = _Board()
    _run_watch(IdleLesson(board=board), [0, 16, 20, 40], relief=True)
    _run_watch(IdleLesson(board=board), [0, 5, 10])
    assert board.created == []
    assert board.comments == []


def test_loop_sink_files_the_lesson_from_the_loops_own_events() -> None:
    board = _Board()
    seen: list[str] = []
    now = [T0]
    sink = idle_lesson_sink(lambda kind, _payload: seen.append(kind), lambda: board, clock=lambda: now[0])
    watch = IdleWatch()
    for minute in (0, 16, 35):
        now[0] = T0 + timedelta(minutes=minute)
        sink("loop.skipped", {"external_id": "GH-12", "reason": "waits on #7"})
        watch.note("loop.skipped", {"external_id": "GH-12", "reason": "waits on #7"})
        for kind, payload in watch.pass_ended(now[0].timestamp(), free_lanes=1, ready={"GH-12"}):
            sink(kind, payload)
    assert "flow.idle" in seen
    assert len(board.created) == 1
