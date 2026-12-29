"""Issue #5731: the night watch stops a loop still alive long after its ``loop.stopped``."""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _fake_loop() -> subprocess.Popen[bytes]:
    """A process whose command line reads like the loop's, without being it."""
    cmd = ["bash", "-c", 'exec -a "python dev-org work --loop --interval 60" sleep 60']
    return subprocess.Popen(cmd)


def _stopped(tmp_path: pathlib.Path, pid: int, seconds_ago: int) -> None:
    """Write the loop's own ``loop.stopped``, as the real loop words it."""
    at = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=seconds_ago)
    payload = {"reason": "drain after a new rig", "pid": pid, "requested_by": {"pid": 1}}
    event = {"event_type": "loop.stopped", "occurred_at": at.isoformat(), "payload": payload}
    (tmp_path / "follow.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")


def _watch_round(tmp_path: pathlib.Path) -> None:
    """Run the watch's linger check once, in throwaway state."""
    shell = (
        f'LOG="{tmp_path}/night-watch.log"\nLOOP_EVENTS="{tmp_path}/follow.jsonl"\n'
        f'LOOP_PID_FILE="{tmp_path}/loop-pid"\nLOOP_EXIT="{tmp_path}/loop-exit"\n'
        'log() { printf "%s\\n" "$*" >>"$LOG"; }\n'
        f'. "{ROOT}/scripts/night-watch-loop-pid.sh"\nsleep 0.3\nstop_lingering_loop\n'
    )
    subprocess.run(["bash", "-c", shell], capture_output=True, text=True, timeout=30, check=True)


def _lingers(tmp_path: pathlib.Path) -> list[dict[str, object]]:
    lines = (tmp_path / "follow.jsonl").read_text(encoding="utf-8").splitlines()
    return [record["payload"] for record in map(json.loads, lines) if record["event_type"] == "loop.linger"]


def test_a_loop_alive_past_the_bound_after_its_stop_is_journaled_and_stopped(tmp_path: pathlib.Path) -> None:
    loop = _fake_loop()
    try:
        _stopped(tmp_path, loop.pid, seconds_ago=600)
        _watch_round(tmp_path)
        assert loop.wait(timeout=10) == -9
    finally:
        loop.kill()
        loop.wait()
    [linger] = _lingers(tmp_path)
    assert linger["pid"] == loop.pid
    assert 600 <= int(str(linger["since_stopped_s"])) < 660
    assert f"stopped lingering loop (pid {loop.pid})" in (tmp_path / "night-watch.log").read_text()


def test_a_loop_that_stopped_a_moment_ago_is_left_to_exit(tmp_path: pathlib.Path) -> None:
    loop = _fake_loop()
    try:
        _stopped(tmp_path, loop.pid, seconds_ago=30)
        _watch_round(tmp_path)
        assert loop.poll() is None
    finally:
        loop.kill()
        loop.wait()
    assert _lingers(tmp_path) == []
