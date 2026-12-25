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
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).parent.parent

#: The watch script up to (but not including) the health/dispatch body: just
#: the variable defaults and function definitions, so a test can source it and
#: drive ``run_daily_backup`` in isolation.
WATCH_FUNCS = (
    (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8").split('log "night watch up')[0]
)

#: The fixed fake "today" the pinned clock returns, so the date guard is exact.
TODAY = "2026-12-14"


def _drive(tmp_path: pathlib.Path, marker_contents: str | None, backup_exit: int) -> dict[str, str]:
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
    harness = tmp_path / "harness.sh"
    # A fake backup command that counts its runs and then exits with the
    # chosen code; the counter is incremented only when the command actually
    # runs, which is the whole fact a test cares about.
    harness.write_text(
        "#!/usr/bin/env bash\n"
        "set -u\n"
        f"{WATCH_FUNCS}\n"
        f'LOG="{log}"\n'
        f'DEV_ORG_HOME="."\n'
        f'BACKUP_LAST_RUN="{marker}"\n'
        f'BACKUP_DATE_CMD="echo {TODAY}"\n'
        f"BACKUP_CMD='n=$(cat {counter} 2>/dev/null || echo 0); "
        f"echo $((n + 1)) > {counter}; exit {backup_exit}'\n"
        "run_daily_backup\n"
        f'after=$(cat {marker} 2>/dev/null || echo "")\n'
        f"runs=$(cat {counter})\n"
        f"python3 -c 'import json,sys; print(json.dumps("
        f'{{"runs": sys.argv[1], "marker_after": sys.argv[2], '
        f'"log": sys.argv[3]}}))\' '
        f'"$runs" "$after" "$(cat {log} 2>/dev/null)"\n',
        encoding="utf-8",
    )
    harness.chmod(0o700)
    done = subprocess.run([str(harness)], capture_output=True, text=True, check=False)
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


# --------------------------------------------------------------------------
# The weekly backup check (ADR-DEV-046): the newest dump is proven to restore
# --------------------------------------------------------------------------

#: The fake "now" the pinned clock returns, a fixed epoch.
NOW_EPOCH = 1_700_000_000


def _drive_weekly(
    tmp_path: pathlib.Path,
    marker_epoch: int | None,
    *,
    interval_s: int,
    check_exit: int,
) -> dict[str, str]:
    """Run ``run_weekly_backup_check`` once; return what it did as JSON.

    The fake clock pins ``now_s`` to :data:`NOW_EPOCH`; the fake check command
    counts its runs and then exits with ``check_exit``. ``marker_epoch`` is what
    the interval marker holds before the call (None for none).
    """
    marker = tmp_path / "backup-check-last-run"
    counter = tmp_path / "check-runs.count"
    log = tmp_path / "watch.log"
    counter.write_text("0", encoding="utf-8")
    if marker_epoch is None:
        marker.unlink(missing_ok=True)
    else:
        marker.write_text(str(marker_epoch), encoding="utf-8")
    harness = tmp_path / "harness-weekly.sh"
    harness.write_text(
        "#!/usr/bin/env bash\n"
        "set -u\n"
        f"{WATCH_FUNCS}\n"
        f'LOG="{log}"\n'
        f'DEV_ORG_HOME="."\n'
        f'BACKUP_CHECK_LAST_RUN="{marker}"\n'
        f"BACKUP_CHECK_INTERVAL_S={interval_s}\n"
        f"now_s() {{ echo {NOW_EPOCH}; }}\n"
        f"BACKUP_CHECK_CMD='n=$(cat {counter} 2>/dev/null || echo 0); "
        f"echo $((n + 1)) > {counter}; exit {check_exit}'\n"
        "run_weekly_backup_check\n"
        f'after=$(cat {marker} 2>/dev/null || echo "")\n'
        f"runs=$(cat {counter})\n"
        f"python3 -c 'import json,sys; print(json.dumps("
        f'{{"runs": sys.argv[1], "marker_after": sys.argv[2], '
        f'"log": sys.argv[3]}}))\' '
        f'"$runs" "$after" "$(cat {log} 2>/dev/null)"\n',
        encoding="utf-8",
    )
    harness.chmod(0o700)
    done = subprocess.run([str(harness)], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        detail = f"rc={done.returncode}\nstdout:\n{done.stdout}\nstderr:\n{done.stderr}"
        raise AssertionError("the weekly check harness failed: " + detail)
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_weekly_check_runs_when_none_has_run_this_week(tmp_path: pathlib.Path) -> None:
    """No marker yet: the check command runs once and now is recorded."""
    result = _drive_weekly(tmp_path, None, interval_s=604800, check_exit=0)
    assert result["runs"] == "1"
    assert result["marker_after"] == str(NOW_EPOCH)


def test_weekly_check_skips_within_the_week(tmp_path: pathlib.Path) -> None:
    """The marker is recent: the check is not run again within the interval."""
    result = _drive_weekly(tmp_path, NOW_EPOCH, interval_s=604800, check_exit=0)
    assert result["runs"] == "0"
    assert result["marker_after"] == str(NOW_EPOCH)


def test_weekly_check_runs_again_after_the_week(tmp_path: pathlib.Path) -> None:
    """The marker is older than the interval: the check runs once more."""
    result = _drive_weekly(tmp_path, NOW_EPOCH - 604800 - 1, interval_s=604800, check_exit=0)
    assert result["runs"] == "1"
    assert result["marker_after"] == str(NOW_EPOCH)


def test_a_failed_weekly_check_still_records_the_run(tmp_path: pathlib.Path) -> None:
    """A failed check runs once and still records now for a next-week retry."""
    result = _drive_weekly(tmp_path, None, interval_s=604800, check_exit=1)
    assert result["runs"] == "1"
    assert result["marker_after"] == str(NOW_EPOCH)
    assert "store backup check failed" in result["log"]
