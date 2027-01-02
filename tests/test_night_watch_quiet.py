"""The night watch never kills a loop that is only quiet (issue #6768).

DEL-R18 says silence alone must never end an attempt. The watch used to kill
the loop outright after 20 minutes with no logged line and no live engine
session, cutting attempts that were only quiet. These tests run the watch's
own round (``ensure_loop_healthy``) against a fake loop process and prove
that a quiet loop is logged once and left running, while a loop whose
process is gone is still started again.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import time
import uuid
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

ROOT = pathlib.Path(__file__).resolve().parents[1]
WATCH = ROOT / "scripts" / "night-watch.sh"
LOOP_PID = ROOT / "scripts" / "night-watch-loop-pid.sh"


def watch_functions() -> str:
    """The watch's functions, without the body that starts the real watch."""
    return WATCH.read_text(encoding="utf-8").split('log "night watch up', maxsplit=1)[0]


def old_trace(path: pathlib.Path) -> pathlib.Path:
    """A trace whose newest event is an hour old: the loop has been quiet."""
    at = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - 3600))
    path.write_text(json.dumps({"kind": "task.progress", "occurred_at": at}) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def fake_loop() -> Iterator[tuple[int, str]]:
    """A process whose command line reads as a delivery loop, with a unique tag."""
    pattern = f"dev-org work --loop quiet-test-{uuid.uuid4().hex}"
    proc = subprocess.Popen(
        ["bash", "-c", f'exec -a "{pattern}" sleep 60'],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(0.3)
    yield proc.pid, pattern
    proc.kill()
    proc.wait()


def harness(tmp_path: pathlib.Path, pattern: str, pid: int, *, rounds: int) -> str:
    """A script that runs ``rounds`` watch rounds with every kill recorded, not sent."""
    lines = [
        f'export NIGHT_WATCH_ENV="{tmp_path}/none.env" DEVORG_STATE_DIR="{tmp_path}/state"',
        "set -u",
        watch_functions(),
        f'. "{LOOP_PID}"',
        f'LOG="{tmp_path}/night-watch.log"',
        f'LOOP_EVENTS="{old_trace(tmp_path / "follow.jsonl")}"',
        f'LOOP_PATTERN="{pattern}"',
        "QUIET_AFTER_S=0",
        'kill() { echo "KILL $*" >>"$LOG"; }',
        "stop_lingering_loop() { :; }",
        "loop_paused() { return 1; }",
        "loop_code_advanced() { return 1; }",
        "live_trace_session() { :; }",
        "live_delivery_running() { return 1; }",
        "live_delivery_issue() { :; }",
        'start_loop() { echo "STARTED" >>"$LOG"; }',
        f"record_loop_pid {pid}",
        *["ensure_loop_healthy"] * rounds,
    ]
    return "\n".join(lines) + "\n"


def run_rounds(tmp_path: pathlib.Path, pattern: str, pid: int, *, rounds: int = 2) -> str:
    """Run the watch's rounds and return its log."""
    script = tmp_path / "harness.sh"
    script.write_text(harness(tmp_path, pattern, pid, rounds=rounds), encoding="utf-8")
    subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=60, check=False)
    log = tmp_path / "night-watch.log"
    return log.read_text(encoding="utf-8") if log.exists() else ""


def test_a_quiet_loop_is_never_killed(tmp_path: pathlib.Path, fake_loop: tuple[int, str]) -> None:
    """A loop silent past the bound, with no engine session, gets no kill and no restart."""
    pid, pattern = fake_loop
    time.sleep(1.1)  # the loop must be older than the bound to count as quiet

    log = run_rounds(tmp_path, pattern, pid)

    assert "KILL" not in log
    assert "killed own loop" not in log
    assert "STARTED" not in log
    assert subprocess.run(["kill", "-0", str(pid)], check=False).returncode == 0


def test_a_quiet_loop_is_logged_once(tmp_path: pathlib.Path, fake_loop: tuple[int, str]) -> None:
    """Over several quiet rounds the watch says once that the loop is quiet."""
    pid, pattern = fake_loop
    time.sleep(1.1)

    log = run_rounds(tmp_path, pattern, pid, rounds=3)

    assert log.count("loop quiet:") == 1
    assert f"pid {pid}" in log


def test_a_lost_loop_is_still_started_again(tmp_path: pathlib.Path) -> None:
    """A loop whose process is gone is started again, as before."""
    pattern = f"dev-org work --loop quiet-test-{uuid.uuid4().hex}"

    log = run_rounds(tmp_path, pattern, 999999, rounds=1)

    assert "STARTED" in log
    assert "KILL" not in log
