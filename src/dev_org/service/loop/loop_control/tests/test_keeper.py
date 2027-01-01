"""The keeper starts a lost loop within 60 s, and nothing else (DEL-R17, issue #6582)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.board.loop import loop_lock
from dev_org.entries.commands.work import loop_stop_reason
from dev_org.service.journal.sinks import loop_journal
from dev_org.service.loop.loop_control import keeper

if TYPE_CHECKING:
    import pathlib

DEAD_PID = 424242
LOCK = loop_lock.LoopLock(version="1.0.0", pid=DEAD_PID, started_at=datetime(2027, 1, 1, tzinfo=UTC))


class FakeClock:
    """A clock that moves only when the keeper sleeps."""

    def __init__(self) -> None:
        """Start at zero seconds."""
        self.now = 0.0

    def sleep(self, seconds: float) -> None:
        """Move the clock on instead of waiting."""
        self.now += seconds


def _parts(
    starts: list[float], clock: FakeClock, *, live: bool = False, stop: bool = False
) -> keeper.KeeperParts:
    """Parts with a fake start that notes the fake time of each start."""
    return keeper.KeeperParts(
        start=lambda: starts.append(clock.now),
        read_lock=lambda: LOCK,
        is_live=lambda _lock: live,
        stop_requested=lambda: stop,
        sleep=clock.sleep,
    )


def test_a_lost_loop_is_started_within_60_seconds() -> None:
    """A loop that dies between two looks is started once, within 60 s of its death."""
    clock = FakeClock()
    starts: list[float] = []
    died_at = 47.0  # the loop dies somewhere inside a round
    parts = keeper.KeeperParts(
        start=lambda: starts.append(clock.now),
        read_lock=lambda: LOCK,
        is_live=lambda _lock: clock.now < died_at or bool(starts),
        stop_requested=lambda: False,
        sleep=clock.sleep,
    )
    assert keeper.keep(parts, rounds=10) == 1
    assert starts[0] > died_at
    assert starts[0] - died_at <= keeper.RESTART_WITHIN_S


def test_a_stop_request_starts_nothing() -> None:
    """While a stop request is in place the keeper starts nothing, round after round."""
    clock = FakeClock()
    starts: list[float] = []
    assert keeper.keep(_parts(starts, clock, stop=True), rounds=5) == 0
    assert starts == []


def test_a_live_loop_starts_nothing() -> None:
    """While the locked process is alive the keeper starts nothing."""
    clock = FakeClock()
    starts: list[float] = []
    assert keeper.keep(_parts(starts, clock, live=True), rounds=5) == 0
    assert starts == []


def test_no_lock_starts_nothing() -> None:
    """A loop that ended cleanly removed its lock, so it is not lost."""
    parts = keeper.KeeperParts(start=lambda: None, read_lock=lambda: None, stop_requested=lambda: False)
    assert not keeper.is_lost(parts)


class _Loop:
    """The part of a board loop the stop reasons read."""

    on_draining = None
    requested_stop = False

    def request_stop(self) -> None:
        """Nothing to stop in a test."""


def test_a_keeper_start_writes_the_old_loops_stop_then_started(tmp_path: pathlib.Path) -> None:
    """The started loop writes ``loop.stopped`` with the old last event time, then ``loop.started``."""
    trace = tmp_path / "follow.jsonl"
    old = {"source": "dev-org-loop", "event_type": "loop.started", "payload": {"pid": DEAD_PID}}
    last = {"source": "dev-org-loop", "event_type": "loop.idle", "occurred_at": "2027-01-01T09:24:00+00:00"}
    trace.write_text("\n".join(json.dumps(record) for record in (old, last)) + "\n", encoding="utf-8")
    events: list[tuple[str, dict[str, object]]] = []

    def lost() -> dict[str, object] | None:
        return loop_journal.lost_loop_stop(trace, alive=lambda _pid: False)

    def start_loop() -> None:
        reasons = loop_stop_reason.StopReasons(
            _Loop(), lambda kind, data: events.append((kind, data)), lost=lost
        )
        reasons.run(lambda: 0)

    parts = keeper.KeeperParts(
        start=start_loop, read_lock=lambda: LOCK, is_live=lambda _l: False, stop_requested=lambda: False
    )
    assert keeper.keep_once(parts)
    assert [kind for kind, _ in events[:2]] == ["loop.stopped", "loop.started"]
    assert events[0][1]["last_event_at"] == "2027-01-01T09:24:00+00:00"
    assert events[0][1]["reason"] == "lost"
