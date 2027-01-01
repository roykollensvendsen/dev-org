"""A loop told to stop picks no new work; a fresh loop takes over (t-GH-1297).

On 17 December a loop asked to stop at 03.50 kept filling its free lanes until
04.09, so the watch's wait never ended and the loop ran old code for half an
hour. Two holes let it: the first pick of a cycle never asked whether a stop
had come in during the cycle's slow steps, and a draining loop removed the
shared stop request as it exited, even when that request was a newer one meant
for the loop beside it. These tests pin both shut, and pin the watch to start a
fresh loop on every code advance, a second one during draining included.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import threading
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from tests.test_loop_restart_adopts import Recorded, issue

from dev_org.core.board.loop import restart_handoff
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.entries.commands.work import loop_drain
from dev_org.foundation.state import forms
from dev_org.model.machines.places import Places

if TYPE_CHECKING:
    from collections.abc import Mapping

    import pytest

    from dev_org.model.board.board import BoardIssue

ROOT = pathlib.Path(__file__).parent.parent
WATCH_FUNCS = (
    (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8").split('log "night watch up')[0]
)


def _wait_for(condition: object, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():  # type: ignore[operator]
            return True
        time.sleep(0.01)
    return False


def _distinct(number: str) -> BoardIssue:
    return issue(number, body=f"- src/file_{number}.py")


def test_a_stop_request_leaves_a_free_lane_and_a_ready_issue_unpicked(tmp_path: pathlib.Path) -> None:
    """AC1/AC3: the stop lands mid-cycle with a lane free and an issue ready; nothing new starts."""
    board = [_distinct("274")]
    record = Recorded()
    stop_author: list[str | None] = [None]
    consumed: list[bool] = []

    def merge_pass() -> str:
        # The second cycle's slow step: the watch asks for a stop, and a
        # ready issue appears for the free lane in the same moment.
        if record.started == ["274"] and stop_author[0] is None:
            stop_author[0] = "dev-org interrupt"
            board.append(_distinct("291"))
        return "nothing to merge"

    hand_off = loop_drain.DrainHandOff(
        record.on_event,
        lambda: consumed.append(True),
        lambda issues, lanes=(): restart_handoff.announce(issues, root=tmp_path, lanes=lanes),
    )
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=record.deliver,
        on_event=record.on_event,
        max_concurrent=2,
        merge_pass=merge_pass,
        stop_requested=lambda: stop_author[0],
        on_draining=hand_off,
    )
    thread = threading.Thread(
        target=lambda: loop.run(max_cycles=None, interval_s=0.01, sleep=lambda _s: time.sleep(0.01)),
        daemon=True,
    )
    thread.start()
    assert _wait_for(lambda: any(kind == loop_drain.DRAINING_EVENT for kind, _ in record.events))
    draining = [p for kind, p in record.events if kind == loop_drain.DRAINING_EVENT]
    assert draining == [{"pid": os.getpid(), "issues": ["274"]}]
    assert restart_handoff.held(root=tmp_path) == {"274": f"draining loop {os.getpid()}"}
    time.sleep(0.1)  # a picking loop would have started the ready issue by now
    assert record.started == ["274"]

    record.releases["274"].set()
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert record.started == ["274"]  # the ready issue is left for the fresh loop
    assert consumed == [True]  # the stop is taken once, as draining begins
    assert hand_off.handed_off
    assert restart_handoff.held(root=tmp_path) == {}


def test_two_draining_loops_keep_each_others_issues(tmp_path: pathlib.Path) -> None:
    """A second loop that drains never wipes the first one's issues, and each clears only its own."""
    sleeper = subprocess.Popen(["sleep", "30"])  # a second live draining process
    try:
        restart_handoff.announce(["274"], root=tmp_path, pid=os.getpid())
        restart_handoff.announce(["291"], root=tmp_path, pid=sleeper.pid)
        assert restart_handoff.held(root=tmp_path) == {
            "274": f"draining loop {os.getpid()}",
            "291": f"draining loop {sleeper.pid}",
        }
        restart_handoff.announce([], root=tmp_path, pid=os.getpid())
        assert restart_handoff.held(root=tmp_path) == {"291": f"draining loop {sleeper.pid}"}
    finally:
        sleeper.kill()
        sleeper.wait()


def _end_on_trace(trace: pathlib.Path, external_id: str) -> None:
    record = {
        "event_type": "loop.delivered",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"external_id": external_id},
    }
    with trace.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")


def _fresh_loop_beside_a_drain(tmp_path: pathlib.Path, asks: list[int]) -> BoardLoop:
    """A fresh loop wired like ``dev-org work``: every hand-off question goes to the run's trace."""

    def held() -> Mapping[str, str]:
        asks.append(1)
        return restart_handoff.held(root=tmp_path, ended=loop_drain.trace_ended)

    def deliver(chosen: BoardIssue) -> str:
        if chosen.external_id == "3":  # the draining loop's issue 1 ends during this look
            _end_on_trace(tmp_path / "follow.jsonl", "1")
        return f"PR-{chosen.external_id}"

    return BoardLoop(
        fetch=lambda: [_distinct(str(number)) for number in range(1, 33)],
        deliver=deliver,
        on_event=lambda _kind, _payload: None,
        max_concurrent=4,
        places=lambda: Places(count=40 - len(held()), short="memory", free="plenty"),
        held_issues=held,
        held_lanes=lambda: restart_handoff.held_lanes(root=tmp_path, ended=loop_drain.trace_ended),
    )


def test_a_look_beside_a_drain_reads_the_trace_tail_once_for_30_issues(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #4015 AC1-3: 30 candidates, many questions, one tail read; an end frees its lane next look."""
    monkeypatch.setenv(forms.CONFIG_DIR_ENV, str(tmp_path))
    tallies: dict[pathlib.Path, loop_drain.EndedTally] = {}
    monkeypatch.setattr(loop_drain, "_TALLIES", tallies)
    trace = tmp_path / "follow.jsonl"
    trace.write_text("x" * (loop_drain.TRACE_TAIL_BYTES + 1000) + "\n", encoding="utf-8")
    restart_handoff.announce(["1", "2"], root=tmp_path, lanes=["a", "b"])
    asks: list[int] = []
    loop = _fresh_loop_beside_a_drain(tmp_path, asks)

    loop.run(max_cycles=1, interval_s=0, sleep=lambda _s: None)
    tally = tallies[trace]
    assert len(asks) > 1  # the look asked the hand-off reader more than once
    assert tally.tail_reads == 1

    loop.run(max_cycles=1, interval_s=0, sleep=lambda _s: None)
    assert tally.tail_reads == 1  # the next look folds in only the lines added since
    held = restart_handoff.held(root=tmp_path, ended=loop_drain.trace_ended)
    assert held == {"2": f"draining loop {os.getpid()}"}
    assert restart_handoff.held_lanes(root=tmp_path, ended=loop_drain.trace_ended) == {"b"}
    restart_handoff.announce([], root=tmp_path)


def test_the_ended_tally_waits_for_a_whole_line_and_restarts_on_a_short_trace(tmp_path: pathlib.Path) -> None:
    """Issue #4015: a half-written end counts once whole, and a new, shorter trace is read afresh."""
    trace = tmp_path / "follow.jsonl"
    _end_on_trace(trace, "7")
    tally = loop_drain.EndedTally(trace)
    assert set(tally()) == {"7"}
    line = json.dumps({"event_type": "loop.failed", "occurred_at": "t", "payload": {"external_id": "8"}})
    with trace.open("a", encoding="utf-8") as handle:
        handle.write(line[:20])
    assert set(tally()) == {"7"}
    with trace.open("a", encoding="utf-8") as handle:
        handle.write(line[20:] + "\n")
    assert set(tally()) == {"7", "8"}
    assert tally.tail_reads == 1
    trace.write_text("", encoding="utf-8")
    _end_on_trace(trace, "9")
    trace.write_text(trace.read_text(encoding="utf-8")[:40], encoding="utf-8")
    assert tally() == {}
    assert tally.tail_reads == 2


def _watch_round(tmp_path: pathlib.Path, rig: pathlib.Path, picker_pid: int | None) -> str:
    """Run one ``loop_code_advanced`` round of the watch; return its log and the actions it took."""
    loops = tmp_path / "state" / "loops"
    loops.mkdir(parents=True, exist_ok=True)
    picker = loops / "picker.json"
    if picker_pid is None:
        picker.unlink(missing_ok=True)
    else:
        picker.write_text(f'{{"pid": {picker_pid}, "role": "picking"}}\n', encoding="utf-8")
    # The watch runs the interrupt through ``timeout``, which finds programs on
    # the path, never a shell function: a stand-in ``uv`` goes first on the path.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake_uv = bin_dir / "uv"
    fake_uv.write_text("#!/bin/sh\necho ACTION-interrupt\n", encoding="utf-8")
    fake_uv.chmod(0o755)
    harness = tmp_path / "round.sh"
    harness.write_text(
        f'set -u\nexport PATH="{bin_dir}:$PATH"\n{WATCH_FUNCS}\n'
        f'LOG="{tmp_path}/watch.log"\n'
        f'DEV_ORG_HOME="{rig}"\n'
        f'LOOP_DRAINING="{tmp_path}/state/loop-draining"\n'
        f'LOOP_PICKER="{picker}"\n'
        f'LOOP_CODE_STATE="{tmp_path}/loop-code-state"\n'
        f'BLOCKED_FILE="{tmp_path}/BLOCKED.md"\n'
        "RESTART_MIN_PERIOD=0\n"
        "code_advance_restart_needed() { return 0; }\n"
        'live_trace_session() { echo "devorg-t-GH-274"; }\n'
        'start_loop() { echo ACTION-fresh-loop; printf "started=%s\\n" '
        '"$(git -C "$DEV_ORG_HOME" rev-parse HEAD)" >"$LOOP_CODE_STATE"; }\n'
        "kill_loop_processes() { echo ACTION-kill; }\n"
        "loop_code_advanced\n"
        f'cat "{tmp_path}/watch.log" 2>/dev/null; : >"{tmp_path}/watch.log"\n',
        encoding="utf-8",
    )
    done = subprocess.run(["bash", str(harness)], capture_output=True, text=True, timeout=60, check=False)
    return done.stdout + done.stderr


def _commit(rig: pathlib.Path, name: str) -> str:
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(rig), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    git("commit", "--allow-empty", "-m", name)
    return git("rev-parse", "HEAD")


def test_a_second_code_advance_during_draining_still_starts_a_fresh_loop(tmp_path: pathlib.Path) -> None:
    """AC2/AC3: every advance hands off at once, even while an older loop still drains."""
    rig = tmp_path / "rig"
    rig.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(rig)], check=True)
    first = _commit(rig, "first")
    (tmp_path / "loop-code-state").write_text(f"started={first}\n", encoding="utf-8")
    old_loop = subprocess.Popen(["sleep", "60"])
    fresh_loop = subprocess.Popen(["sleep", "60"])
    try:
        # The first advance: the running loop is asked to stop.
        _commit(rig, "second")
        assert "ACTION-interrupt" in _watch_round(tmp_path, rig, picker_pid=old_loop.pid)
        # It has not reached its boundary yet; a live session is no reason to kill it.
        assert "ACTION" not in _watch_round(tmp_path, rig, picker_pid=old_loop.pid)
        # It stops picking and drains: the fresh loop starts on the free lanes at once.
        restart_handoff.announce(["274"], root=tmp_path / "state", pid=old_loop.pid)
        assert "ACTION-fresh-loop" in _watch_round(tmp_path, rig, picker_pid=None)

        # A second advance while the old loop still drains: the fresh loop is asked to stop.
        _commit(rig, "third")
        assert "ACTION-interrupt" in _watch_round(tmp_path, rig, picker_pid=fresh_loop.pid)
        # The old loop's live hand-off must not start a third loop beside a picking one.
        assert "ACTION" not in _watch_round(tmp_path, rig, picker_pid=fresh_loop.pid)
        # The fresh loop drains too: another fresh loop starts at once, with no wait on the old one.
        restart_handoff.announce(["291"], root=tmp_path / "state", pid=fresh_loop.pid)
        log = _watch_round(tmp_path, rig, picker_pid=None)
        assert "ACTION-fresh-loop" in log
        assert "ACTION-kill" not in log
        assert set(restart_handoff.held(root=tmp_path / "state")) == {"274", "291"}
    finally:
        for process in (old_loop, fresh_loop):
            process.kill()
            process.wait()
