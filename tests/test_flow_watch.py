"""Replay a recorded idle spell through the loop's wired flow watch (issue #5710, epic #3611).

The December trace of issue #3534 holds a spell where lanes stood free while
ready issues waited on a split that kept failing, and no relief rule fits its
skip reasons. It is replayed through the idle watch the board loop runs and
the event sink ``dev-org work`` hands it (``unexplained_idle_sink``), the one
path that files an idle lesson. The board is a double that remembers what was
filed; any process start or network socket fails the test, so the replay
starts no engine and reaches no real GitHub.
"""

from __future__ import annotations

import json
import socket
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from dev_org.core.observe.flow.flow.unexplained_idle import GRACE
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.service.loop.loop_wiring.stall_facts import unexplained_idle_sink

TRACE = Path(__file__).parent / "data" / "idle_spells" / "3534_split_keeps_failing.jsonl"

#: The skip reason the replayed spell waits on, which no relief rule fits.
WAITS_ON = "it must be split first"


class _Board:
    """The lesson board: its open issues are the ones filed here, so a second spell finds the first."""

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


def _records() -> list[dict[str, object]]:
    lines = TRACE.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _ready_after(ready: set[str], kind: str, payload: dict[str, object]) -> None:
    """Count a skipped issue as ready unless its skip says it is not labelled ready."""
    if kind == "loop.skipped" and "not labelled ready" not in str(payload.get("reason") or ""):
        ready.add(str(payload.get("external_id")))


def _renamed(payload: object, suffix: str) -> dict[str, object]:
    """A record's payload with its issue number given ``suffix``, so it names another issue."""
    assert isinstance(payload, dict)
    if not suffix or "external_id" not in payload:
        return payload
    return {**payload, "external_id": f"{payload['external_id']}{suffix}"}


class _Replay:
    """The recorded trace fed through the idle watch into the wired sink, on the trace's own clock."""

    def __init__(self, board: _Board) -> None:
        self.seen: list[tuple[str, dict[str, object]]] = []
        self.now = datetime.fromisoformat(str(_records()[0]["occurred_at"]))
        self.sink = unexplained_idle_sink(
            lambda kind, payload: self.seen.append((kind, payload)), lambda: board, clock=lambda: self.now
        )

    def spell(self, shift: timedelta, suffix: str = "") -> None:
        """Replay the trace ``shift`` after it was recorded, then let the loop run past the grace.

        A ``suffix`` renames every issue, so the spell waits with the same skip reason on other issues.
        """
        watch, ready = IdleWatch(), set[str]()
        for record in _records():
            kind, payload = str(record["event_type"]), _renamed(record["payload"], suffix)
            self.now = datetime.fromisoformat(str(record["occurred_at"])) + shift
            _ready_after(ready, kind, payload)
            events = watch.note(kind, payload)
            if kind in ("loop.picked", "loop.no_eligible"):
                events += watch.pass_ended(self.now.timestamp(), free_lanes=1, ready=set(ready))
            for event, sent in events:
                self.sink(event, sent)
        self.now += GRACE
        self.sink("loop.tick", {})
        self.sink("flow.idle_ended", {})

    def kinds(self, kind: str) -> list[dict[str, object]]:
        return [payload for seen, payload in self.seen if seen == kind]


@pytest.fixture(autouse=True)
def _no_engine_no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail on any process start or socket, so no engine runs and no real GitHub is called."""

    def refuse(*_args: object, **_kwargs: object) -> None:
        msg = "the replay may start no process and open no socket"
        raise AssertionError(msg)

    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)


def test_a_recorded_unexplained_spell_files_one_prio1_lesson_with_its_excerpt() -> None:
    """Criterion 1: the replayed spell files one prio:1 lesson quoting its records and its item."""
    board = _Board()
    replay = _Replay(board)
    replay.spell(timedelta(0))
    assert len(board.created) == 1
    filed = board.created[0]
    labels = filed["labels"]
    assert isinstance(labels, tuple)
    assert "prio:1" in labels
    body = str(filed["body"])
    assert f"waited on {WAITS_ON}" in body
    assert '"event_type": "flow.idle"' in body
    assert "Skip reasons:" in body
    assert board.comments == []
    assert [p["issue"] for p in replay.kinds("flow.lesson_filed")] == ["issue #901"]


def test_the_same_recorded_spell_coming_back_comments_on_the_open_lesson() -> None:
    """Criterion 2: the spell coming back a day later comments on the open lesson and files no second."""
    board = _Board()
    replay = _Replay(board)
    replay.spell(timedelta(0))
    replay.spell(timedelta(days=1))
    assert len(board.created) == 1
    assert [number for number, _ in board.comments] == ["901"]
    assert f"on {WAITS_ON} again" in board.comments[0][1]
    assert [p["issue"] for p in replay.kinds("flow.lesson_commented")] == ["issue #901"]


def test_another_spell_with_the_same_skip_reason_comments_on_the_open_lesson() -> None:
    """Issue #5791, criterion 2: other issues waiting for the same reason comment, and file no second."""
    board = _Board()
    replay = _Replay(board)
    replay.spell(timedelta(0))
    replay.spell(timedelta(days=1), suffix="9")
    assert len(board.created) == 1
    assert [number for number, _ in board.comments] == ["901"]
    assert "34379" in board.comments[0][1]
    assert "34379" not in str(board.created[0]["body"])


def test_a_replayed_unexplained_spell_files_one_lesson_and_records_no_relief() -> None:
    """Issue #5791, criterion 3: the kept trace files exactly one lesson, and no relief is recorded."""
    board = _Board()
    replay = _Replay(board)
    replay.spell(timedelta(0))
    assert len(board.created) == 1
    assert len(replay.kinds("flow.lesson_filed")) == 1
    assert replay.kinds("flow.relieved") == []
    unexplained = replay.kinds("flow.unexplained")
    assert len(unexplained) == 1
    reasons = unexplained[0]["skip_reasons"]
    assert isinstance(reasons, list)
    assert reasons[0] == WAITS_ON


def test_the_replay_proves_both_from_a_recorded_trace_without_engine_or_github() -> None:
    """Criterion 3: replays of the kept trace file once, then comment, with no engine and no network."""
    board = _Board()
    replay = _Replay(board)
    for day in range(3):
        replay.spell(timedelta(days=day))
    assert len(board.created) == 1
    assert [number for number, _ in board.comments] == ["901", "901"]
    assert replay.kinds("flow.lesson_failed") == []
