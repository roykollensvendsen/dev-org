"""A disk block lifts itself, and an old rig never loops (issue #1790).

On 19 December at 06.01 the blockage check blocked on a nearly full disk. By
06.30 the disk had room again, but the notice stayed, the rig stayed behind
main, and the watch restarted a loop that refused ``stale_checkout`` about
every 45 seconds. These tests source the watch's functions with a fake ``df``
on the path and a rig one commit behind its origin.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).parent.parent
WATCH_TEXT = (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8")
WATCH_FUNCS = WATCH_TEXT.split('log "night watch up')[0]


def _fake_df(tmp_path: pathlib.Path, free_gb: int) -> pathlib.Path:
    """A ``df`` that reports ``free_gb`` gigabytes free, in a folder put first on the path."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    df = bin_dir / "df"
    free = free_gb * 1024**3
    df.write_text(
        "#!/bin/sh\necho 'Filesystem 1-blocks Used Available Capacity Mounted'\n"
        f"echo 'fake 1 1 {free} 50% /home'\n",
        encoding="utf-8",
    )
    df.chmod(0o755)
    return bin_dir


def _run(tmp_path: pathlib.Path, body: str, free_gb: int = 11, rig: pathlib.Path | None = None) -> str:
    """Source the watch's functions in throwaway state and run ``body``."""
    harness = tmp_path / "harness.sh"
    harness.write_text(
        f"set -u\n{WATCH_FUNCS}\n"
        f'. "{ROOT}/scripts/night-watch-stale-sync.sh"\n'
        f'. "{ROOT}/scripts/night-watch-block-lift.sh"\n'
        f'LOG="{tmp_path}/night-watch.log"\n'
        f'BLOCKED_FILE="{tmp_path}/BLOCKED.md"\n'
        f'BLOCK_LIFT_STREAK="{tmp_path}/block-lift-streak"\n'
        f'STALE_SYNC_MARKER="{tmp_path}/stale-sync-blocked"\n'
        f'STALE_SYNC_HOLD="{tmp_path}/stale-sync-hold"\n'
        f'LOOP_EVENTS="{tmp_path}/follow.jsonl"\n'
        f'PIN_FILE="{tmp_path}/no-pin"\n'
        f'DEV_ORG_HOME="{rig or tmp_path}"\n'
        f"{body}\n",
        encoding="utf-8",
    )
    env = {**os.environ, "PATH": f"{_fake_df(tmp_path, free_gb)}:{os.environ['PATH']}"}
    cmd = ["bash", str(harness)]
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False, env=env)
    return done.stdout.strip()


def _log(tmp_path: pathlib.Path) -> str:
    log = tmp_path / "night-watch.log"
    return log.read_text(encoding="utf-8") if log.exists() else ""


def _disk_notice(tmp_path: pathlib.Path) -> None:
    (tmp_path / "BLOCKED.md").write_text(
        "# DEV-ORG BLOCKED\n\n## Why\n\nDisk is nearly full (4 GB free on /home)\n", encoding="utf-8"
    )


def test_a_disk_block_is_lifted_after_two_good_checks(tmp_path: pathlib.Path) -> None:
    """AC1: one good check keeps the notice; the second moves it aside and logs "block lifted"."""
    _disk_notice(tmp_path)
    _run(tmp_path, "lift_measured_block")
    assert (tmp_path / "BLOCKED.md").exists()
    _run(tmp_path, "lift_measured_block")
    assert not (tmp_path / "BLOCKED.md").exists()
    aside = list(tmp_path.glob("BLOCKED-disk-*.md"))
    assert len(aside) == 1
    assert "Disk is nearly full" in aside[0].read_text(encoding="utf-8")
    assert "block lifted" in _log(tmp_path)


def test_a_bad_check_between_good_ones_keeps_the_block(tmp_path: pathlib.Path) -> None:
    """AC1: the two good checks must be in a row."""
    _disk_notice(tmp_path)
    _run(tmp_path, "lift_measured_block", free_gb=11)
    _run(tmp_path, "lift_measured_block", free_gb=3)
    _run(tmp_path, "lift_measured_block", free_gb=11)
    assert (tmp_path / "BLOCKED.md").exists()
    assert "block lifted" not in _log(tmp_path)


def test_a_block_with_an_unmeasurable_cause_stays(tmp_path: pathlib.Path) -> None:
    """AC1: aborted work cannot be measured again, so that notice is left for the operator."""
    (tmp_path / "BLOCKED.md").write_text(
        "Disk is nearly full (4 GB); Aborted delivery branches found (1 worktrees)\n", encoding="utf-8"
    )
    _run(tmp_path, "lift_measured_block; lift_measured_block")
    assert (tmp_path / "BLOCKED.md").exists()


def _git(repo: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def _commit(repo: pathlib.Path, name: str) -> str:
    (repo / name).write_text(name, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", name)
    return _git(repo, "rev-parse", "HEAD")


def _rig_one_behind(tmp_path: pathlib.Path) -> tuple[pathlib.Path, str, str]:
    """A rig cloned from an origin that then gained one commit; with the loop's refusal."""
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _commit(origin, "base.txt")
    rig = tmp_path / "rig"
    _git(tmp_path, "clone", "-q", str(origin), str(rig))
    old = _git(rig, "rev-parse", "HEAD")
    new = _commit(origin, "fix.txt")
    event = {"event_type": "loop.refused", "payload": {"reason": "stale_checkout", "head": old[:8]}}
    (tmp_path / "follow.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")
    return rig, old, new


_ROUND = (
    "NIGHT_WATCH_NO_START=0\nloop_running() { return 1; }\nlive_delivery_issue() { :; }\n"
    'started=0\nstart_loop() { started=1; }\nensure_loop_healthy\necho "started=$started"'
)


def test_a_stale_refusal_moves_the_rig_to_main_even_while_blocked(tmp_path: pathlib.Path) -> None:
    """AC2: a rig one commit behind is moved to main under a disk block, then the loop starts."""
    rig, old, new = _rig_one_behind(tmp_path)
    _disk_notice(tmp_path)
    assert _run(tmp_path, _ROUND, free_gb=3, rig=rig) == "started=1"
    assert _git(rig, "rev-parse", "HEAD") == new
    assert f"rig synced after stale_checkout refusal: {old[:8]}" in _log(tmp_path)


def test_a_synced_rig_clears_an_old_hold(tmp_path: pathlib.Path) -> None:
    """AC2: a hold left from an earlier failure must not let a later failure skip its ten minutes."""
    rig, _old, _new = _rig_one_behind(tmp_path)
    (tmp_path / "stale-sync-hold").write_text("1\n", encoding="utf-8")
    assert _run(tmp_path, _ROUND, rig=rig) == "started=1"
    assert not (tmp_path / "stale-sync-hold").exists()


def test_an_unsyncable_rig_waits_ten_minutes_before_the_next_start(tmp_path: pathlib.Path) -> None:
    """AC2: when the rig cannot move, the next start waits 10 minutes, never a tight cycle."""
    rig, _old, _new = _rig_one_behind(tmp_path)
    _git(rig, "remote", "set-url", "origin", str(tmp_path / "gone"))
    assert _run(tmp_path, _ROUND, rig=rig) == "started=0"
    assert _run(tmp_path, _ROUND, rig=rig) == "started=0"  # 45 s later: still held
    assert "holding the next loop start for 600s" in _log(tmp_path)
    # Ten minutes on, the hold is over and one more start is tried.
    (tmp_path / "stale-sync-hold").write_text("1\n", encoding="utf-8")
    assert _run(tmp_path, _ROUND, rig=rig) == "started=1"
    assert "hold over; trying the loop again" in _log(tmp_path)


_FAKE_UV = """#!/bin/sh
echo "paid=${DEVORG_PAID_RUNS-unset} lanes=${LANES-unset}" >>"$HOME/loops"
"""

#: Start a loop and wait until the fake one has written its line.
_START = """
start_and_wait() {
    local before; before=$(cat "$HOME/loops" 2>/dev/null | wc -l)
    start_loop
    for _ in $(seq 100); do
        [ "$(cat "$HOME/loops" 2>/dev/null | wc -l)" -gt "$before" ] && return
        sleep 0.05
    done
}
"""


def _watch_with_settings(tmp_path: pathlib.Path, settings: str, body: str) -> list[str]:
    """One running watch that read ``settings`` when it started; the environment each loop got."""
    env_file = tmp_path / "night-watch.env"
    env_file.write_text(settings, encoding="utf-8")
    uv = _fake_df(tmp_path, 11) / "uv"
    uv.write_text(_FAKE_UV, encoding="utf-8")
    uv.chmod(0o755)
    funcs = WATCH_FUNCS.replace('SCRIPT_DIR="$(cd', f'SCRIPT_DIR="{ROOT}/scripts" # "$(cd', 1)
    harness = tmp_path / "harness.sh"
    harness.write_text(f"{funcs}\n{_START}\n{body}\n", encoding="utf-8")
    env = {
        "PATH": f"{uv.parent}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "DEV_ORG_HOME": str(tmp_path / "rig" if (tmp_path / "rig").exists() else tmp_path),
        "NIGHT_WATCH_ENV": str(env_file),
        "NIGHT_WATCH_LOG": str(tmp_path / "night-watch.log"),
        "LOOP_EVENTS": str(tmp_path / "follow.jsonl"),
        "LOOP_CODE_STATE": str(tmp_path / "loop-code-state"),
        "DEVORG_STATE_DIR": str(tmp_path),
    }
    subprocess.run(["bash", str(harness)], capture_output=True, timeout=60, check=False, env=env)
    return (tmp_path / "loops").read_text(encoding="utf-8").splitlines()


def test_the_second_loop_gets_a_setting_changed_after_the_first(tmp_path: pathlib.Path) -> None:
    """Issue #3083 AC1, AC2: a value changed and one added between two starts reach the second loop."""
    change = 'printf "DEVORG_PAID_RUNS=on\\nLANES=2\\n" >"$NIGHT_WATCH_ENV"'
    loops = _watch_with_settings(
        tmp_path, "DEVORG_PAID_RUNS=off\n", f"start_and_wait\n{change}\nstart_and_wait"
    )
    assert loops == ["paid=off lanes=unset", "paid=on lanes=2"]


def test_a_setting_deleted_from_the_file_is_gone_from_the_next_loop(tmp_path: pathlib.Path) -> None:
    """Issue #3083 AC1: the watch still exports the old value, but the new loop must not get it."""
    delete = 'echo "LANES=2" >"$NIGHT_WATCH_ENV"'
    loops = _watch_with_settings(
        tmp_path, "export DEVORG_PAID_RUNS=on\nLANES=2\n", f"start_and_wait\n{delete}\nstart_and_wait"
    )
    assert loops == ["paid=on lanes=2", "paid=unset lanes=2"]


def test_a_trial_delivery_gets_the_current_settings_too(tmp_path: pathlib.Path) -> None:
    """Issue #3083 AC1: the one-cycle loop that proves new code reads the file again as well."""
    _rig, _old, new = _rig_one_behind(tmp_path)
    change = 'echo "DEVORG_PAID_RUNS=on" >"$NIGHT_WATCH_ENV"'
    loops = _watch_with_settings(
        tmp_path, "DEVORG_PAID_RUNS=off\n", f"{change}\nrun_pin_trial {new} {new[:8]}"
    )
    assert loops == ["paid=on lanes=unset"]


def test_the_log_names_the_settings_file_and_its_change_time_at_each_start(tmp_path: pathlib.Path) -> None:
    """Issue #3083 AC3: every start logs the file and when it was last changed."""
    touch = 'touch -d "2026-12-22 {}" "$NIGHT_WATCH_ENV"'
    body = f"{touch.format('20:30:00')}\nstart_and_wait\n{touch.format('20:35:00')}\nstart_and_wait"
    _watch_with_settings(tmp_path, "DEVORG_PAID_RUNS=on\n", body)
    lines = [line.split(" ", 1)[1] for line in _log(tmp_path).splitlines() if "loop settings" in line]
    read = f"loop settings read from {tmp_path}/night-watch.env, last changed 2026-12-22"
    assert lines == [f"{read} 20:30:00", f"{read} 20:35:00"]


def _own_loop(tmp_path: pathlib.Path, body: str) -> str:
    """Source the watch's own-loop helpers in throwaway state and run ``body``."""
    shell = (
        f'LOG="{tmp_path}/night-watch.log"\nLOOP_EVENTS="{tmp_path}/follow.jsonl"\n'
        f'LOOP_PID_FILE="{tmp_path}/loop-pid"\nLOOP_EXIT="{tmp_path}/loop-exit"\n'
        'log() { printf "%s\\n" "$*" >>"$LOG"; }\n'
        f'. "{ROOT}/scripts/night-watch-loop-pid.sh"\n{body}\n'
    )
    done = subprocess.run(["bash", "-c", shell], capture_output=True, text=True, timeout=30, check=False)
    return done.stdout.strip()


def _stopped(tmp_path: pathlib.Path, at: str, reason: str) -> None:
    event = {"event": "loop.stopped", "occurred_at": at, "payload": {"reason": reason}}
    (tmp_path / "follow.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")


def test_the_old_loop_end_names_a_reason_written_after_it_started(tmp_path: pathlib.Path) -> None:
    """Issue #2256 AC1: a `loop.stopped` written after the loop started is its reason."""
    (tmp_path / "loop-pid").write_text("pid=1\nstarted=1766264700\n", encoding="utf-8")
    _stopped(tmp_path, "2025-12-20T21:10:00+00:00", "drain after a new rig")
    _own_loop(tmp_path, "log_old_loop_end")
    assert _log(tmp_path) == "old loop ended: exit code unknown; reason: drain after a new rig\n"


def test_an_earlier_loops_reason_is_not_blamed_for_a_kill(tmp_path: pathlib.Path) -> None:
    """Issue #2256 AC1: a `loop.stopped` from before the loop started says it was likely killed."""
    (tmp_path / "loop-pid").write_text("pid=1\nstarted=1766264700\n", encoding="utf-8")
    _stopped(tmp_path, "2025-12-20T21:04:00+00:00", "drain after a new rig")
    _own_loop(tmp_path, "log_old_loop_end")
    log = _log(tmp_path)
    assert "drain after a new rig" not in log
    assert log == "old loop ended: exit code unknown; reason: none written after it started, likely killed\n"


def _fake_loop() -> subprocess.Popen[bytes]:
    """A process whose command line reads like the loop's, without being it."""
    cmd = ["bash", "-c", 'exec -a "python dev-org work --loop --interval 60" sleep 60']
    return subprocess.Popen(cmd)


def test_the_kill_takes_only_the_recorded_loop(tmp_path: pathlib.Path) -> None:
    """Issue #2256 AC2: a second process with the same command line survives the kill."""
    own, other = _fake_loop(), _fake_loop()
    try:
        _own_loop(tmp_path, f"sleep 0.3; record_loop_pid {own.pid}; kill_loop_processes")
        assert own.wait(timeout=10) == -9
        assert other.poll() is None
        assert f"killed own loop (pid {own.pid})" in _log(tmp_path)
    finally:
        for proc in (own, other):
            proc.kill()
            proc.wait()


def test_the_kill_without_a_recorded_loop_kills_nothing(tmp_path: pathlib.Path) -> None:
    """Issue #2256 AC2: with no pid on record, no process is killed by its command line."""
    other = _fake_loop()
    try:
        _own_loop(tmp_path, "sleep 0.3; kill_loop_processes")
        assert other.poll() is None
        assert "kill skipped: no live loop recorded by this watch" in _log(tmp_path)
    finally:
        other.kill()
        other.wait()
