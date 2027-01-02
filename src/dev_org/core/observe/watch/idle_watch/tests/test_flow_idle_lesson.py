"""An idle spell no relief rule explains files one lesson issue (issues #3637 and #3989).

The idle watch names a spell with ``flow.idle`` once lanes stood free past the
limit while ready issues waited. When no relief explains it, one ``prio:1``
lesson is filed, and a later spell with the same blocker comments on it
instead of opening another. The first tests drive the flow lesson itself; the
last ones run the real board loop with the work command's sink, the one path
that files a lesson since issue #3989 removed the loop's own.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.observe.flow.flow.unexplained_idle import UnexplainedIdle as IdleLesson
from dev_org.core.observe.watch.idle_watch.idle import IDLE_LIMIT_S, IdleWatch
from dev_org.core.observe.watch.idle_watch.tests.test_idle_relief_record import WAITING, LateLabeller, issue
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring.stall_facts import unexplained_idle_sink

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
    sink = unexplained_idle_sink(
        lambda kind, _payload: seen.append(kind), lambda: board, clock=lambda: now[0]
    )
    watch = IdleWatch()
    for minute in (0, 16, 35):
        now[0] = T0 + timedelta(minutes=minute)
        sink("loop.skipped", {"external_id": "GH-12", "reason": "waits on #7"})
        watch.note("loop.skipped", {"external_id": "GH-12", "reason": "waits on #7"})
        for kind, payload in watch.pass_ended(now[0].timestamp(), free_lanes=1, ready={"GH-12"}):
            sink(kind, payload)
    assert "flow.idle" in seen
    assert len(board.created) == 1


Events = list[tuple[str, dict[str, object]]]
BLOCKER = "no acceptance criteria"


class Board:
    """The lesson board the real loop files on: what it holds, and what was filed or commented."""

    def __init__(self, *, broken: bool = False) -> None:
        self.created: list[dict[str, object]] = []
        self.comments: list[tuple[str, str]] = []
        self.broken = broken

    def fetch_changes(self) -> list[dict[str, object]]:
        if self.broken:
            msg = "board unreachable"
            raise RuntimeError(msg)
        return [{"number": c["number"], "body": c["body"]} for c in self.created]

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del milestone
        number = str(3700 + len(self.created))
        self.created.append({"number": number, "title": title, "body": body, "labels": labels})
        return number

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


def _unclear(number: str) -> BoardIssue:
    """A ready issue the loop skips with a reason that names no issue: no criteria."""
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"type:delivery", "prio:2", "ready"}),
        body="## Why\n\nNeeded.\n",
        dependencies={},
    )


def _run(board_issues: list[BoardIssue], lessons: Board, events: Events, *, groom: bool = False) -> None:
    """One loop run of ten passes, a third of the idle limit apart, its events through the work sink."""
    now = [0.0]
    sink = unexplained_idle_sink(
        lambda kind, payload: events.append((kind, payload)),
        lambda: lessons,
        clock=lambda: T0 + timedelta(seconds=now[0]),
    )
    loop = BoardLoop(
        fetch=lambda: list(board_issues),
        deliver=lambda chosen: chosen.external_id,
        on_event=sink,
        clock=lambda: now[0],
    )
    if groom:
        loop.idle_groom = LateLabeller(board_issues, now).step()
    loop.run(max_cycles=10, sleep=lambda s: now.__setitem__(0, now[0] + s), interval_s=IDLE_LIMIT_S / 3)


def _kinds(events: Events, prefix: str) -> list[str]:
    return [kind for kind, _ in events if kind.startswith(prefix)]


def test_an_unexplained_spell_files_one_lesson_through_one_path() -> None:
    """The real loop: one prio:1 lesson for the spell, and a later spell comments on it."""
    lessons = Board()
    first: Events = []
    _run([_unclear("3801"), _unclear("3802")], lessons, first)
    assert _kinds(first, "flow.lesson") == ["flow.lesson_filed"]
    assert len(lessons.created) == 1
    filed = lessons.created[0]
    assert "prio:1" in str(filed["labels"])
    assert BLOCKER in str(filed["body"])
    assert dict(first)["flow.lesson_filed"]["issue"] == "issue #3700"
    assert dict(first)["flow.lesson_filed"]["rule"] == "idle-unexplained"

    second: Events = []
    _run([_unclear("3805"), _unclear("3806")], lessons, second)
    assert _kinds(second, "flow.lesson") == ["flow.lesson_commented"]
    assert len(lessons.created) == 1
    assert [number for number, _ in lessons.comments] == ["3700"]


def test_a_relieved_spell_files_no_lesson() -> None:
    """A spell on an issue a relief rule lifts files none."""
    relieved_board = [*(issue(n, "ready", depends="3325") for n in WAITING), issue("3325")]
    lessons = Board()
    events: Events = []
    _run(relieved_board, lessons, events, groom=True)
    assert _kinds(events, "flow.")[:3] == ["flow.idle", "flow.relieved", "flow.idle_ended"]
    assert _kinds(events, "flow.lesson") == []
    assert not lessons.created
    assert not lessons.comments


def test_a_failed_idle_lesson_never_stops_the_loop() -> None:
    """A board that refuses records one ``flow.lesson_failed``, and the loop keeps picking."""
    broken = Board(broken=True)
    failed: Events = []
    _run([_unclear("3801")], broken, failed)
    kinds = [kind for kind, _ in failed]
    assert _kinds(failed, "flow.lesson") == ["flow.lesson_failed"]
    assert dict(failed)["flow.lesson_failed"]["error"] == "board unreachable"
    assert "loop.skipped" in kinds[kinds.index("flow.lesson_failed") :]
