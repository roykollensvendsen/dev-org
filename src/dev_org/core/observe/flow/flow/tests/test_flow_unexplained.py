"""An idle spell no flow rule explains files one lesson issue (issue #4049, epic #3611).

The tests drive the loop's own sink of ``dev-org work`` with a real idle watch,
built with the owner-blocker rule as the board loop builds it. A spell a relief
acts on, or one only the owner can lift, is explained and files nothing; any
other spell past the limit files one ``prio:1`` lesson, then comments on it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.observe.flow.flow.owner_blocker import owner_blocker
from dev_org.core.observe.flow.flow.unexplained import OWNER_RULE, RELIEF_RULE, explaining_rule, skip_reasons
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
    return {"item": groups[0]["item"]} if groups else None


class _Replay:
    """The loop's sink and idle watch, fed one spell after another on one clock."""

    def __init__(self, board: _Board) -> None:
        self.now = T0
        self.seen: list[str] = []
        self.sink = unexplained_idle_sink(
            lambda kind, _p: self.seen.append(kind), lambda: board, clock=lambda: self.now
        )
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


def test_an_unexplained_spell_files_a_lesson_with_records_and_skip_reasons() -> None:
    board = _Board()
    _Replay(board).spell(UNEXPLAINED)
    assert len(board.created) == 1
    filed = board.created[0]
    labels = filed["labels"]
    assert isinstance(labels, tuple)
    assert "prio:1" in labels
    assert "lesson" in labels
    body = str(filed["body"])
    assert '"event_type": "flow.idle"' in body
    assert f"Skip reasons:\n\n- {UNEXPLAINED}" in body


def test_a_later_unexplained_spell_comments_on_the_open_lesson() -> None:
    board = _Board()
    replay = _Replay(board)
    replay.spell(UNEXPLAINED)
    replay.spell(UNEXPLAINED)
    assert len(board.created) == 1
    assert [number for number, _ in board.comments] == ["901"]
    assert UNEXPLAINED in board.comments[0][1]


def test_a_replay_of_explained_and_unexplained_spells_files_exactly_one() -> None:
    board = _Board()
    replay = _Replay(board)
    replay.spell(UNEXPLAINED, relieve_at=20)
    replay.spell(PROTECTED)
    replay.spell(UNEXPLAINED)
    assert len(board.created) == 1
    assert board.comments == []
    assert "flow.lesson_filed" in replay.seen


def test_the_rule_that_explains_a_spell_is_named() -> None:
    owner = {
        "event_type": "flow.idle",
        "payload": {"blocker": "PR #20", "owner_blocker": "a protected pull request"},
    }
    relief = {"event_type": "flow.relieved", "payload": {"blocker": "#7"}}
    plain = {"event_type": "flow.idle", "payload": {"blocker": "#7", "groups": [{"reasons": ["a", "b"]}]}}
    assert explaining_rule([owner], "PR #20") == OWNER_RULE
    assert explaining_rule([plain, relief], "#7") == RELIEF_RULE
    assert explaining_rule([plain], "#7") is None
    assert skip_reasons([plain, plain]) == ["a", "b"]
