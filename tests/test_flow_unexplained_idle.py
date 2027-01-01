"""An idle spell no relief rule explains files one lesson issue (issue #3963, epic #3611).

Issue #3963 asks again for what issue #3637 built: the loop's event sink
hands the idle watch's ``flow.idle`` records to the idle lesson, which files
one ``prio:1`` issue per unexplained spell, or comments on the open one.
These tests drive that wired path, the sink of ``dev-org work``, with the
real idle watch, so the criteria are proven where the loop runs them.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.service.loop.loop_wiring.stall_facts import unexplained_idle_sink

T0 = datetime(2026, 12, 25, 9, 0, tzinfo=UTC)
REASON = "waits on #7"


class _Board:
    """The lesson board: the open issues it reads, and what was filed or commented."""

    def __init__(self) -> None:
        self.issues: list[dict[str, object]] = []
        self.created: list[dict[str, object]] = []
        self.comments: list[tuple[str, str]] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return self.issues

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del milestone
        self.created.append({"title": title, "body": body, "labels": labels})
        return str(900 + len(self.created))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


def _loop(board: _Board, minutes: list[float], *, relief_at: float | None = None) -> list[str]:
    """Run the loop's sink over passes at the given minutes; return the event kinds it passed on."""
    seen: list[str] = []
    now = [T0]
    sink = unexplained_idle_sink(
        lambda kind, _payload: seen.append(kind), lambda: board, clock=lambda: now[0]
    )
    watch = IdleWatch()
    for minute in minutes:
        now[0] = T0 + timedelta(minutes=minute)
        skip: dict[str, object] = {"external_id": "GH-12", "reason": REASON}
        sink("loop.skipped", skip)
        events = watch.note("loop.skipped", skip)
        if relief_at is not None and minute >= relief_at:
            events += watch.note("backlog.blocker_ready", {"external_id": "GH-7", "ready_check": "passed"})
        events += watch.pass_ended(now[0].timestamp(), free_lanes=2, ready={"GH-12"})
        for kind, payload in events:
            sink(kind, payload)
    return seen


def test_an_unexplained_idle_spell_files_one_lesson() -> None:
    board = _Board()
    seen = _loop(board, [0, 5, 10, 16, 20, 31, 35, 40])
    assert "flow.idle" in seen
    assert len(board.created) == 1
    filed = board.created[0]
    assert "prio:1" in str(filed["labels"])
    body = str(filed["body"])
    assert '"event_type": "flow.idle"' in body
    assert REASON in body
    assert board.comments == []


def test_a_repeated_spell_comments_on_the_open_lesson() -> None:
    board = _Board()
    _loop(board, [0, 16, 35])
    board.issues = [{"number": "901", "body": board.created[0]["body"]}]
    _loop(board, [0, 16, 35, 40])
    assert len(board.created) == 1
    assert [number for number, _ in board.comments] == ["901"]
    assert REASON in board.comments[0][1]


def test_an_explained_or_short_spell_files_nothing() -> None:
    board = _Board()
    _loop(board, [0, 16, 20, 40], relief_at=20)
    _loop(board, [0, 5, 10])
    assert board.created == []
    assert board.comments == []
