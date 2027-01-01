"""Pin each acceptance criterion of the unexplained idle lesson (t-GH-4444, epic #3611).

The flow watch records ``flow.idle`` while lanes stand free and ready issues
wait on one blocker. When no flow rule explains the spell, one ``prio:1``
lesson is filed whose body holds the ``flow.idle`` records and the skip
reasons; a later spell on the same blocker comments on the open lesson instead
of filing a second; and a spell a rule relieves files nothing. These three
tests drive the wired sink of ``dev-org work`` with the real idle watch, one
per acceptance criterion, so each is pinned by name.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.observe.flow.flow.owner_blocker import owner_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.service.loop.loop_wiring.stall_facts import unexplained_idle_sink

T0 = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
UNEXPLAINED = "waits on #7"
PROTECTED = "waits on PR #20, protected class"


class _Board:
    """The lesson board: the open issues it reads, and what was filed or commented."""

    def __init__(self) -> None:
        self.created: list[dict[str, object]] = []
        self.comments: list[tuple[str, str]] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return [{"number": str(901 + n), "body": issue["body"]} for n, issue in enumerate(self.created)]

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del milestone
        self.created.append({"title": title, "body": body, "labels": labels})
        return str(900 + len(self.created))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


def _top(groups: list[dict[str, object]]) -> dict[str, object] | None:
    """The idle watch's picker: the largest group, as the board loop builds it."""
    return {"item": groups[0]["item"]} if groups else None


class _Replay:
    """The work sink and the idle watch, fed one spell after another on one clock."""

    def __init__(self, board: _Board) -> None:
        self.now = T0
        self.seen: list[str] = []

        def record(kind: str, _payload: dict[str, object]) -> None:
            self.seen.append(kind)

        self.sink = unexplained_idle_sink(record, lambda: board, clock=lambda: self.now)
        self.watch = IdleWatch(top_blocker=_top, owner_blocker=owner_blocker)

    def _pass(self, reason: str, *, relieve: bool, ready: set[str]) -> None:
        skip: dict[str, object] = {"external_id": "GH-12", "reason": reason}
        self.sink("loop.skipped", skip)
        events = self.watch.note("loop.skipped", skip)
        if relieve:
            events += self.watch.note(
                "backlog.blocker_ready", {"external_id": "GH-7", "ready_check": "passed"}
            )
        events += self.watch.pass_ended(self.now.timestamp(), free_lanes=2, ready=ready)
        for kind, payload in events:
            self.sink(kind, payload)

    def spell(self, reason: str, *, relieve_at: float | None = None) -> None:
        """One spell of 40 minutes waiting on ``reason``, then one pass with nothing waiting."""
        start = self.now
        for minute in (0, 5, 10, 16, 20, 31, 35, 40):
            self.now = start + timedelta(minutes=minute)
            self._pass(reason, relieve=relieve_at is not None and minute >= relieve_at, ready={"GH-12"})
        self.now += timedelta(minutes=1)
        self._pass(reason, relieve=False, ready=set())
        self.now += timedelta(minutes=30)


def test_criterion_1_files_one_prio1_lesson_with_records_and_skip_reasons() -> None:
    """Criterion 1: a long unexplained spell files one prio:1 lesson with the excerpt and skip reasons."""
    board = _Board()
    _Replay(board).spell(UNEXPLAINED)
    assert len(board.created) == 1
    filed = board.created[0]
    labels = filed["labels"]
    assert isinstance(labels, tuple)
    assert "prio:1" in labels
    body = str(filed["body"])
    assert '"event_type": "flow.idle"' in body
    assert f"Skip reasons:\n\n- {UNEXPLAINED}" in body
    assert board.comments == []


def test_criterion_2_same_item_comments_on_the_open_lesson() -> None:
    """Criterion 2: a later spell on the same blocker comments on the open lesson, not a second issue."""
    board = _Board()
    replay = _Replay(board)
    replay.spell(UNEXPLAINED)
    replay.spell(UNEXPLAINED)
    assert len(board.created) == 1
    assert [number for number, _ in board.comments] == ["901"]


def test_criterion_3_a_rule_explains_and_relieves_files_nothing() -> None:
    """Criterion 3: a spell a relief rule explains and relieves files no lesson and comments on none."""
    board = _Board()
    replay = _Replay(board)
    replay.spell(UNEXPLAINED, relieve_at=20)
    replay.spell(PROTECTED)
    assert board.created == []
    assert board.comments == []
    assert "flow.lesson_filed" not in replay.seen
