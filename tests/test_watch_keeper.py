"""The night watch gets a keeper outside itself, and a last word (issue #1068).

On 15 December the night watch died without a line in its log, and nothing
started it again, so the delivery loop stayed down for 25 minutes after a
planned restart. These tests prove the three acceptance criteria:

1. ``scripts/watch-keeper.sh`` starts a watch when none runs in the rig's
   folder, leaves a running one alone, and ``--install`` writes a systemd user
   timer that runs it every few minutes.
2. The watch's EXIT and signal traps (``scripts/night-watch-last-word.sh``)
   write the reason and exit status as the log's last line, and the watch
   installs them before its long-running cycle.
3. A keeper start is logged with its time.

Every run uses a throwaway rig folder holding a fake watch, so the real watch
on the machine is never matched, started, or stopped: the keeper counts only a
watch whose working folder is the rig's.
"""

from __future__ import annotations

import os
import pathlib
import re
import signal
import subprocess
import time
from typing import TYPE_CHECKING, NamedTuple

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

ROOT = pathlib.Path(__file__).parent.parent
KEEPER = ROOT / "scripts" / "watch-keeper.sh"
LAST_WORD = ROOT / "scripts" / "night-watch-last-word.sh"
WATCH = ROOT / "scripts" / "night-watch.sh"

#: A stand-in watch: records its pid, then idles until killed (the trailing
#: ``true`` stops bash from exec-ing the sleep and losing its own command line).
FAKE_WATCH = 'echo $$ > "$PWD/watch.pid"\nfor _ in $(seq 600); do sleep 0.1; done\ntrue\n'


def _rig(tmp_path: pathlib.Path) -> pathlib.Path:
    rig = tmp_path / "rig"
    (rig / "scripts").mkdir(parents=True)
    (rig / "scripts" / "night-watch.sh").write_text(FAKE_WATCH, encoding="utf-8")
    return rig


def _env(tmp_path: pathlib.Path, rig: pathlib.Path) -> dict[str, str]:
    return {
        **os.environ,
        "DEV_ORG_HOME": str(rig),
        "DEV_ORG_CONFIG_DIR": str(tmp_path / "config"),
        "NIGHT_WATCH_LOG": str(tmp_path / "night-watch.log"),
    }


def _keep(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    cmd = ["bash", str(KEEPER), *args]
    return subprocess.run(cmd, check=False, env=env, capture_output=True, text=True, timeout=30)


def _wait_pid(rig: pathlib.Path) -> int:
    pid_file = rig / "watch.pid"
    for _ in range(100):
        if pid_file.exists() and pid_file.read_text().strip():
            return int(pid_file.read_text())
        time.sleep(0.05)
    msg = "the keeper did not start the watch"
    raise AssertionError(msg)


class Started(NamedTuple):
    """A rig, its environment, the keeper's run, and the watch it started."""

    rig: pathlib.Path
    env: dict[str, str]
    result: subprocess.CompletedProcess[str]
    pid: int


@pytest.fixture
def started(tmp_path: pathlib.Path) -> Iterator[Started]:
    """A rig whose watch the keeper started once; the fake watch is killed after."""
    rig = _rig(tmp_path)
    env = _env(tmp_path, rig)
    result = _keep(env)
    pid = _wait_pid(rig)
    try:
        yield Started(rig, env, result, pid)
    finally:
        os.kill(pid, signal.SIGKILL)


def test_keeper_starts_a_watch_when_none_runs(started: Started) -> None:
    """AC1: no watch in the rig's folder, so the keeper starts one there."""
    assert started.result.returncode == 0, started.result.stderr
    assert pathlib.Path(f"/proc/{started.pid}/cwd").readlink() == started.rig.resolve()
    cmdline = pathlib.Path(f"/proc/{started.pid}/cmdline").read_bytes().split(b"\0")
    assert cmdline[:2] == [b"bash", b"scripts/night-watch.sh"]


def test_keeper_leaves_a_running_watch_alone(started: Started, tmp_path: pathlib.Path) -> None:
    """AC1: a second check while one watch runs starts no second one."""
    (started.rig / "watch.pid").unlink()
    assert _keep(started.env).returncode == 0
    time.sleep(0.5)
    assert not (started.rig / "watch.pid").exists()
    log = (tmp_path / "night-watch.log").read_text(encoding="utf-8")
    assert log.count("watch-keeper: started") == 1


def test_keeper_logs_each_start_with_its_time(started: Started, tmp_path: pathlib.Path) -> None:
    """AC3: the start is one line with the time, the date and the new pid."""
    lines = (tmp_path / "night-watch.log").read_text(encoding="utf-8").splitlines()
    starts = [line for line in lines if "watch-keeper: started" in line]
    assert len(starts) == 1
    shape = r"^\d\d:\d\d:\d\d watch-keeper: started the night watch .* on \d{4}-\d\d-\d\d$"
    assert re.match(shape, starts[0])
    assert f"pid {started.pid})" in starts[0]


def test_keeper_paused_by_the_off_file_starts_nothing(tmp_path: pathlib.Path) -> None:
    """An operator who stops the watch on purpose can pause the keeper."""
    rig = _rig(tmp_path)
    env = _env(tmp_path, rig)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "night-watch.off").touch()
    assert _keep(env).returncode == 0
    time.sleep(0.3)
    assert not (rig / "watch.pid").exists()


def test_install_writes_a_user_timer_every_few_minutes(tmp_path: pathlib.Path) -> None:
    """AC1: ``--install`` writes a systemd user timer and service, and enables the timer."""
    rig = _rig(tmp_path)
    calls = tmp_path / "systemctl.calls"
    fake = tmp_path / "systemctl"
    fake.write_text(f'#!/bin/sh\necho "$*" >> {calls}\n', encoding="utf-8")
    fake.chmod(0o755)
    env = _env(tmp_path, rig)
    env |= {"XDG_CONFIG_HOME": str(tmp_path / "xdg"), "WATCH_KEEPER_SYSTEMCTL": str(fake)}
    result = _keep(env, "--install")
    assert result.returncode == 0, result.stderr
    units = tmp_path / "xdg" / "systemd" / "user"
    timer = (units / "dev-org-watch-keeper.timer").read_text(encoding="utf-8")
    service = (units / "dev-org-watch-keeper.service").read_text(encoding="utf-8")
    assert "OnUnitActiveSec=3min" in timer
    assert "WantedBy=timers.target" in timer
    assert "KillMode=process" in service
    assert f"ExecStart=/usr/bin/env bash {KEEPER.resolve()}" in service
    assert "--user enable --now dev-org-watch-keeper.timer" in calls.read_text(encoding="utf-8")


def _last_word(tmp_path: pathlib.Path, body: str) -> tuple[int, str]:
    """Run a shell that installs the last word, then ``body``; return status and last log line."""
    log = tmp_path / "watch.log"
    script = (
        "set -u\n"
        f'log() {{ printf "%s %s\\n" "$(date +%H:%M:%S)" "$*" >> {log}; }}\n'
        f". {LAST_WORD}\ninstall_watch_last_word\n{body}\n"
    )
    proc = subprocess.run(["bash", "-c", script], check=False, capture_output=True, text=True, timeout=30)
    return proc.returncode, log.read_text(encoding="utf-8").splitlines()[-1]


def test_a_signal_writes_its_name_and_status_last(tmp_path: pathlib.Path) -> None:
    """AC2: a watch killed by a trappable signal names it and its status."""
    status, last = _last_word(tmp_path, "kill -TERM $$\nsleep 5")
    assert status == 143
    assert last.endswith("night watch exiting: killed by SIGTERM (exit status 143)")


def test_a_stated_exit_writes_its_reason_and_status_last(tmp_path: pathlib.Path) -> None:
    """AC2: a path that exits on purpose names its reason."""
    status, last = _last_word(tmp_path, 'WATCH_EXIT_REASON="retired as a duplicate generation"; exit 0')
    assert status == 0
    assert last.endswith("night watch exiting: retired as a duplicate generation (exit status 0)")


def test_an_unplanned_error_still_writes_a_last_line(tmp_path: pathlib.Path) -> None:
    """AC2: an unbound variable under ``set -u`` kills the shell, and still logs."""
    status, last = _last_word(tmp_path, 'echo "$no_such_variable"')
    assert status != 0
    assert last.endswith(f"night watch exiting: ended without a stated reason (exit status {status})")


def test_the_watch_installs_its_last_word_before_the_cycle() -> None:
    """AC2: the long-running watch installs the traps after the one-shot health path, before its cycle."""
    text = WATCH.read_text(encoding="utf-8")
    install = text.index('. "$SCRIPT_DIR/night-watch-last-word.sh" && install_watch_last_word')
    assert text.index('if [ "${1:-}" = "--health" ]') < install < text.index("\nwhile true; do")
    assert 'WATCH_EXIT_REASON="retired as a duplicate generation"; exit 0' in text
