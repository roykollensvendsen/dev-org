"""The night watch runs the store's daily backup at most once a day (t-GH-276).

The watch is the only thing scheduled on the rig, so it owns the once-a-day
backup of the durable log store. These tests prove the cadence: when the date
marker names a past day (or none), ``run_daily_backup`` runs the backup
command and records today, and a call whose marker already names today does
not run it again. A failed backup still records the day, so a dead store is
not hammered round after round; the command itself writes the failure's
reason to the trace and the watch log (proved in tests/test_backup.py).

The watch function is sourced from scripts/night-watch.sh (which has no
source-call guard), as the other watch tests do, and driven with a fake
backup command and a pinned clock so nothing on the machine is touched.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
from datetime import UTC, datetime

ROOT = pathlib.Path(__file__).parent.parent

#: The watch script up to (but not including) the health/dispatch body: just
#: the variable defaults and function definitions, so a test can source it and
#: drive ``run_daily_backup`` in isolation.
#: The harness lives in a temporary folder, so the watch's own source line for
#: its backup file is pointed at the checkout's copy.
WATCH_FUNCS = (
    (ROOT / "scripts" / "night-watch.sh")
    .read_text(encoding="utf-8")
    .split('log "night watch up')[0]
    .replace('"$SCRIPT_DIR/night-watch-backup.sh"', f'"{ROOT}/scripts/night-watch-backup.sh"')
)

#: The fixed fake "today" the pinned clock returns, so the date guard is exact.
TODAY = "2026-12-14"
#: The pinned clock, as the harness sets it; ``None`` keeps the watch's own.
PINNED = f"echo {TODAY}"


def _drive(
    tmp_path: pathlib.Path, marker_contents: str | None, backup_exit: int, clock: str | None = PINNED
) -> dict[str, str]:
    """Run ``run_daily_backup`` once; return what it did as a small JSON object.

    The fake clock reports :data:`TODAY`; the fake backup command records how
    often it was asked (a counter file) and then exits with ``backup_exit``.
    ``marker_contents`` is what the date marker holds before the call (None
    for no marker). The harness prints a JSON line with the run count, the
    marker after the call, and the watch log's text, so the test can assert
    the command ran (or not) and that today was recorded.
    """
    marker = tmp_path / "backup-last-run"
    counter = tmp_path / "runs.count"
    log = tmp_path / "watch.log"
    counter.write_text("0", encoding="utf-8")
    if marker_contents is None:
        marker.unlink(missing_ok=True)
    else:
        marker.write_text(marker_contents, encoding="utf-8")
    trace = tmp_path / "follow.jsonl"
    harness = tmp_path / "harness.sh"
    # The settings go in before the watch's functions, as the rig's environment
    # does, so the watch's own defaults are the ones under test.
    clock_line = f'BACKUP_DATE_CMD="{clock}"\n' if clock is not None else ""
    # A fake backup command that counts its runs and then exits with the
    # chosen code; the counter is incremented only when the command actually
    # runs, which is the whole fact a test cares about.
    harness.write_text(
        "#!/usr/bin/env bash\n"
        "set -u\n"
        f'NIGHT_WATCH_LOG="{log}"\n'
        f'DEV_ORG_HOME="."\n'
        f'BACKUP_LAST_RUN="{marker}"\n'
        f'BACKUP_TRACE="{trace}"\n'
        f"{clock_line}"
        f"BACKUP_CMD='n=$(cat {counter} 2>/dev/null || echo 0); "
        f"echo $((n + 1)) > {counter}; exit {backup_exit}'\n"
        f"{WATCH_FUNCS}\n"
        "run_daily_backup\n"
        f'after=$(cat {marker} 2>/dev/null || echo "")\n'
        f"runs=$(cat {counter})\n"
        f"python3 -c 'import json,sys; print(json.dumps("
        f'{{"runs": sys.argv[1], "marker_after": sys.argv[2], '
        f'"log": sys.argv[3], "trace": sys.argv[4]}}))\' '
        f'"$runs" "$after" "$(cat {log} 2>/dev/null)" "$(cat {trace} 2>/dev/null)"\n',
        encoding="utf-8",
    )
    harness.chmod(0o700)
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path)}
    done = subprocess.run([str(harness)], capture_output=True, text=True, check=False, env=env)
    if done.returncode != 0:
        detail = f"rc={done.returncode}\nstdout:\n{done.stdout}\nstderr:\n{done.stderr}"
        raise AssertionError("the backup harness failed: " + detail)
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_first_call_runs_the_backup_and_records_today(tmp_path: pathlib.Path) -> None:
    """No day yet marked: the command runs once and today is recorded."""
    result = _drive(tmp_path, marker_contents=None, backup_exit=0)
    assert result["runs"] == "1"
    assert result["marker_after"] == TODAY


def test_a_day_already_recorded_does_not_rerun(tmp_path: pathlib.Path) -> None:
    """The marker holds today: the command is not run again."""
    result = _drive(tmp_path, marker_contents=TODAY, backup_exit=0)
    assert result["runs"] == "0"
    assert result["marker_after"] == TODAY


def test_a_failed_backup_still_records_today(tmp_path: pathlib.Path) -> None:
    """A failed backup runs once and still records today for a next-day retry."""
    result = _drive(tmp_path, marker_contents=None, backup_exit=1)
    assert result["runs"] == "1"
    assert result["marker_after"] == TODAY
    assert "store backup failed" in result["log"]


def test_the_watch_own_clock_runs_the_backup_and_marks_the_day(tmp_path: pathlib.Path) -> None:
    """The watch's default date command gives a day, so the backup runs (issue #4451).

    The old default reached ``date`` with its quotes, gave no day, and the
    step returned before the backup on every round since 14.12.
    """
    result = _drive(tmp_path, marker_contents=None, backup_exit=0, clock=None)
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    assert result["runs"] == "1"
    assert result["marker_after"] == today
    assert "store backup stored" in result["log"]
    assert result["trace"] == ""


def test_a_failed_backup_journals_a_missed_day(tmp_path: pathlib.Path) -> None:
    """A failing backup command writes a ``store.backup_missed`` event to the trace."""
    result = _drive(tmp_path, marker_contents=None, backup_exit=1)
    event = json.loads(result["trace"].splitlines()[-1])
    assert event["event_type"] == "store.backup_missed"
    assert event["payload"]["reason"] == "the backup command failed"


def test_a_clock_without_a_date_is_said_on_the_log_and_trace(tmp_path: pathlib.Path) -> None:
    """A date command that gives nothing no longer skips the backup in silence."""
    result = _drive(tmp_path, marker_contents=None, backup_exit=0, clock="false")
    assert result["runs"] == "0"
    assert "the date command gave no date" in result["log"]
    assert json.loads(result["trace"])["event_type"] == "store.backup_missed"
