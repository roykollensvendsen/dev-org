"""An unexplained idle spell files one lesson issue, then comments on it (epic #3611).

When free lanes and startable issues stand side by side past the watch's
limit and no flow rule names a blocker, one ``prio:1`` lesson is filed whose
body holds the skip reasons and the ``flow.idle`` trace excerpt of the spell.
While that issue stays open a later unexplained spell comments on it instead
of filing a second; a spell a rule explains files nothing. Each unexplained
spell also writes one ``flow.unexplained`` record (issue #4347). These tests drive
the wired sink of ``dev-org work`` with the real idle watch against a stand-in
board, so no network call is made.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.observe.flow.flow.owner_blocker import owner_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.service.loop.loop_wiring.stall_facts import unexplained_idle_sink

T0 = datetime(2026, 12, 25, 9, 0, tzinfo=UTC)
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
        self.written: list[dict[str, object]] = []
        self.sink = unexplained_idle_sink(self._write, lambda: board, clock=lambda: self.now)
        self.watch = IdleWatch(top_blocker=_top, owner_blocker=owner_blocker)

    def _write(self, kind: str, payload: dict[str, object]) -> None:
        self.seen.append(kind)
        if kind == "flow.unexplained":
            self.written.append(payload)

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


def test_an_unexplained_spell_files_one_prio1_lesson_with_skip_reasons_and_the_excerpt() -> None:
    """Criterion 1: free lanes and startable issues past the limit file exactly one prio:1 issue."""
    board = _Board()
    _Replay(board).spell(UNEXPLAINED)
    assert len(board.created) == 1
    filed = board.created[0]
    labels = filed["labels"]
    assert isinstance(labels, tuple)
    assert "prio:1" in labels
    assert "lesson" in labels
    body = str(filed["body"])
    assert "Free lanes: 2" in body
    assert f"Skip reasons:\n\n- {UNEXPLAINED}" in body
    assert '"event_type": "flow.idle"' in body
    assert board.comments == []


def test_a_later_unexplained_spell_comments_on_the_open_lesson() -> None:
    """Criterion 2: while the issue is open, a later unexplained spell comments, not a second issue."""
    board = _Board()
    replay = _Replay(board)
    replay.spell(UNEXPLAINED)
    replay.spell(UNEXPLAINED)
    assert len(board.created) == 1
    assert [number for number, _ in board.comments] == ["901"]
    assert UNEXPLAINED in board.comments[0][1]


def test_a_spell_a_rule_explains_files_nothing() -> None:
    """Criterion 2: a spell a rule explains (a relief acts on its blocker) files nothing."""
    board = _Board()
    replay = _Replay(board)
    replay.spell(UNEXPLAINED, relieve_at=20)
    replay.spell(PROTECTED)
    assert board.created == []
    assert board.comments == []
    assert "flow.lesson_filed" not in replay.seen


def test_a_spell_a_relief_rule_matches_writes_no_unexplained_record() -> None:
    """Issue #4347, criterion 3: a replayed spell a relief acts on writes no ``flow.unexplained``."""
    replay = _Replay(_Board())
    replay.spell(UNEXPLAINED, relieve_at=20)
    assert "flow.relieved" in replay.seen
    assert replay.written == []


def test_a_spell_no_rule_matches_writes_exactly_one_unexplained_record() -> None:
    """Issue #4347, criteria 1 and 3: one record with start, free lanes, waiting issues and skip reasons."""
    replay = _Replay(_Board())
    replay.spell(UNEXPLAINED)
    assert len(replay.written) == 1
    record = replay.written[0]
    assert record["started_at"] == T0.isoformat()
    assert record["free_lanes"] == 2
    assert record["waiting"] == ["GH-12"]
    assert record["skip_reasons"] == [UNEXPLAINED]


def test_the_same_spell_writes_no_second_record_until_the_lanes_were_busy() -> None:
    """Issue #4347, criterion 2: a repeated ``flow.idle`` adds nothing; a spell after busy lanes adds one."""
    replay = _Replay(_Board())
    start = replay.now
    for minute in (0, 16, 35, 52):
        replay.now = start + timedelta(minutes=minute)
        replay.sink("flow.idle", {"blocker": "#7", "free_lanes": 2, "waiting": ["GH-12"], "idle_s": 600})
        replay.now += timedelta(minutes=16)
        replay.sink("loop.skipped", {})
    assert len(replay.written) == 1
    replay.sink("flow.idle_ended", {"blocker": "#7", "ended_by": "picked"})
    replay.spell(UNEXPLAINED)
    assert len(replay.written) == 2
