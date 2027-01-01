"""Every end of the loop process leaves ``loop.stopped`` with its reason (issue #1826)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.entries.commands.work import loop_stop_reason

if TYPE_CHECKING:
    from dev_org.model.board.board import BoardIssue

WATCH_LOOP_PID = Path(__file__).resolve().parents[7] / "scripts" / "night-watch-loop-pid.sh"


class _Drain:
    """A drain hook that hands its stop to the loop beside it."""

    handed_off = False

    def __call__(self, _issues: list[BoardIssue]) -> None:
        """Take the in-flight issues; nothing to do here."""


def _loop(events: list[tuple[str, dict[str, object]]]) -> BoardLoop:
    """A real board loop over an empty board."""
    return BoardLoop(fetch=list, deliver=lambda _issue: None, on_event=lambda e, p: events.append((e, p)))


def _stopped(events: list[tuple[str, dict[str, object]]]) -> list[dict[str, object]]:
    return [payload for name, payload in events if name == "loop.stopped"]


def test_a_loop_ended_by_a_signal_says_which_signal() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    loop = _loop(events)
    reasons = loop_stop_reason.StopReasons(loop, loop.on_event)
    previous = {s: signal.getsignal(s) for s in loop_stop_reason.STOP_SIGNALS}
    try:
        reasons.install_signals()
        os.kill(os.getpid(), signal.SIGTERM)
        reasons.run(lambda: loop.run(max_cycles=3, interval_s=0))
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
    [payload] = _stopped(events)
    assert payload["reason"] == "signal SIGTERM"
    assert set(payload) >= {"reason", "ran_s", "last_event_at", "runs_on"}


def test_a_crashing_loop_leaves_its_traceback_tail_and_exit_code(tmp_path: Path) -> None:
    events: list[tuple[str, dict[str, object]]] = []
    loop = _loop(events)
    reasons = loop_stop_reason.StopReasons(loop, loop.on_event)

    def body() -> int:
        return reasons.run(lambda: (_ for _ in ()).throw(RuntimeError("the board read broke")))

    exit_file = tmp_path / "loop-exit"
    with pytest.raises(RuntimeError):
        loop_stop_reason.exit_noted(body, exit_file)
    [payload] = _stopped(events)
    reason = str(payload["reason"])
    assert reason.startswith("crash: ")
    assert "RuntimeError: the board read broke" in reason
    assert "Traceback" in reason or "line" in reason
    assert exit_file.read_text(encoding="utf-8").startswith("code=1\n")


def test_a_marker_stop_and_a_drain_are_named() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    loop = _loop(events)
    loop.request_stop()
    loop_stop_reason.StopReasons(loop, loop.on_event).run(lambda: 0)
    drain = _Drain()
    drain.handed_off = True
    loop.on_draining = drain
    loop_stop_reason.StopReasons(loop, loop.on_event).run(lambda: 0)
    assert [p["reason"] for p in _stopped(events)] == ["stop marker", "drain after a new rig"]


def test_a_run_writes_its_start_first_and_its_stop_names_the_same_process() -> None:
    """A reader can tell this run's events from the last one's (CLI-R46)."""
    events: list[tuple[str, dict[str, object]]] = []
    loop = _loop(events)
    loop_stop_reason.StopReasons(loop, loop.on_event).run(lambda: 0)
    assert [name for name, _ in events] == ["loop.started", "loop.stopped"]
    assert [payload["pid"] for _, payload in events] == [os.getpid()] * 2


def test_a_clean_end_writes_its_exit_code(tmp_path: Path) -> None:
    exit_file = tmp_path / "loop-exit"
    assert loop_stop_reason.exit_noted(lambda: 0, exit_file) == 0
    assert exit_file.read_text(encoding="utf-8").startswith("code=0\n")


def test_the_watch_logs_the_old_loops_exit_code_and_reason(tmp_path: Path) -> None:
    events = tmp_path / "follow.jsonl"
    stopped = {
        "event": "loop.stopped",
        "occurred_at": "2026-12-20T21:10:00+00:00",
        "payload": {"reason": "signal SIGHUP"},
    }
    events.write_text(json.dumps(stopped) + "\n")
    (tmp_path / "loop-exit").write_text("code=0\npid=1\n")
    (tmp_path / "loop-pid").write_text("pid=1\nstarted=1797800000\n")  # 2026-12-20 20.53 UTC
    log = tmp_path / "watch.log"
    shell = f'log() {{ printf "%s\\n" "$*" >>"$LOG"; }}\n. "{WATCH_LOOP_PID}"\nlog_old_loop_end\n'
    env = {
        "PATH": os.environ["PATH"],
        "LOG": str(log),
        "LOOP_EVENTS": str(events),
        "LOOP_EXIT": str(tmp_path / "loop-exit"),
        "LOOP_PID_FILE": str(tmp_path / "loop-pid"),
    }
    subprocess.run(["bash", "-c", shell], env=env, check=True)
    assert log.read_text() == "old loop ended: exit code 0; reason: signal SIGHUP\n"
    assert not (tmp_path / "loop-exit").exists()
