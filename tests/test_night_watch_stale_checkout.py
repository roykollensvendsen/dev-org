"""The watch syncs the rig before restarting a loop that refused a stale checkout (t-GH-1404).

On 17 December from 16.03 to 16.21 the rig sat at f156b1ba while main was at
62e1b0e2. Every loop the watch started refused at once (``loop.refused`` with
reason ``stale_checkout``) and the watch started the next 20 s later: 52
refusals, no sync. These tests source the watch's functions, point the rig at a
throwaway clone, and drive ``ensure_loop_healthy`` with a dead loop whose last
event is that refusal.
"""

from __future__ import annotations

import json
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).parent.parent

#: The watch's variable defaults and functions, without its dispatch body.
WATCH_TEXT = (ROOT / "scripts" / "night-watch.sh").read_text(encoding="utf-8")
WATCH_FUNCS = WATCH_TEXT.split('log "night watch up')[0]


def _git(repo: pathlib.Path, *args: str) -> str:
    """Run one git command in a throwaway repo, returning its stdout."""
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def _commit(repo: pathlib.Path, name: str) -> str:
    """Create one commit in ``repo`` and return its sha."""
    (repo / name).write_text(name, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", name)
    return _git(repo, "rev-parse", "HEAD")


def _origin_and_rig(tmp_path: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    """A throwaway origin with one commit, and a rig cloned from it."""
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _commit(origin, "base.txt")
    rig = tmp_path / "rig"
    _git(tmp_path, "clone", "-q", str(origin), str(rig))
    return origin, rig


def _refused(events: pathlib.Path, head: str) -> None:
    """Write the loop's last event: a stale-checkout refusal at ``head``."""
    event = {
        "event_type": "loop.refused",
        "source": "dev-org-loop",
        "occurred_at": "2026-12-17T15:21:43.132478+00:00",
        "payload": {"reason": "stale_checkout", "head": head[:8], "needed": "62e1b0e2"},
    }
    events.write_text(json.dumps(event) + "\n", encoding="utf-8")


def _round(tmp_path: pathlib.Path, rig: pathlib.Path, extra: str = "") -> str:
    """Run one ``ensure_loop_healthy`` with a dead loop; return ``started=<n>``."""
    harness = tmp_path / "harness.sh"
    harness.write_text(
        f"set -u\n{WATCH_FUNCS}\n"
        f'. "{ROOT}/scripts/night-watch-stale-sync.sh"\n'
        f'LOG="{tmp_path}/night-watch.log"\n'
        f'DEV_ORG_HOME="{rig}"\n'
        f'BLOCKED_FILE="{tmp_path}/BLOCKED.md"\n'
        f'STALE_SYNC_MARKER="{tmp_path}/stale-sync-blocked"\n'
        f'STALE_SYNC_HOLD="{tmp_path}/stale-sync-hold"\n'
        f'LOOP_EVENTS="{tmp_path}/follow.jsonl"\n'
        f'PIN_FILE="{tmp_path}/no-pin"\n'
        "NIGHT_WATCH_NO_START=0\n"
        "loop_running() { return 1; }\n"
        "live_delivery_issue() { :; }\n"
        "started=0\n"
        "start_loop() { started=1; }\n"
        f"{extra}\n"
        "ensure_loop_healthy\n"
        'echo "started=$started"\n',
        encoding="utf-8",
    )
    done = subprocess.run(["bash", str(harness)], capture_output=True, text=True, timeout=60, check=False)
    return done.stdout.strip()


def _log(tmp_path: pathlib.Path) -> str:
    """The throwaway watch log."""
    log = tmp_path / "night-watch.log"
    return log.read_text(encoding="utf-8") if log.exists() else ""


def test_a_stale_refusal_fast_forwards_the_rig_before_the_next_loop(tmp_path: pathlib.Path) -> None:
    """AC1 and AC3: the rig is synced, then the loop starts, and the sync is logged."""
    origin, rig = _origin_and_rig(tmp_path)
    old = _git(rig, "rev-parse", "HEAD")
    new = _commit(origin, "fix.txt")
    _refused(tmp_path / "follow.jsonl", old)
    # A blockage notice (the nearly full disk) must not hold the sync back.
    (tmp_path / "BLOCKED.md").write_text("DEV-ORG BLOCKED: disk\n", encoding="utf-8")

    assert _round(tmp_path, rig) == "started=1"
    assert _git(rig, "rev-parse", "HEAD") == new
    assert f"rig synced after stale_checkout refusal: {old[:8]} -> {new[:8]}" in _log(tmp_path)


def test_an_unsyncable_rig_stops_restarts_and_writes_one_blockage(tmp_path: pathlib.Path) -> None:
    """AC2 and AC3: a failed sync holds the loop and writes one notice naming both causes."""
    _origin, rig = _origin_and_rig(tmp_path)
    old = _git(rig, "rev-parse", "HEAD")
    _refused(tmp_path / "follow.jsonl", old)
    # The fetch fails as it does on a full disk.
    _git(rig, "remote", "set-url", "origin", str(tmp_path / "gone"))
    disk = "STALE_SYNC_DISK_FREE_GB=2"

    assert _round(tmp_path, rig, disk) == "started=0"
    assert _round(tmp_path, rig, disk) == "started=0"  # the next round holds too

    notice = (tmp_path / "BLOCKED.md").read_text(encoding="utf-8")
    assert notice.count("Loop refuses a stale checkout") == 1  # one blockage, not one per round
    assert f"stale_checkout): the rig is at {old[:8]}" in notice
    assert "fetch of origin main failed" in notice
    assert "disk free: 2 GB" in notice
    log = _log(tmp_path)
    assert log.count("rig sync skipped after stale_checkout refusal: fetch of origin main failed") == 2
    assert "not restarting the loop" in log


def test_a_rig_moved_by_hand_lets_the_loop_start(tmp_path: pathlib.Path) -> None:
    """AC3: once the rig has moved past the refused commit, the skip is logged and the loop starts."""
    origin, rig = _origin_and_rig(tmp_path)
    old = _git(rig, "rev-parse", "HEAD")
    _refused(tmp_path / "follow.jsonl", old)
    _commit(origin, "fix.txt")
    _git(rig, "pull", "-q", "--ff-only")  # the supervisor's hand sync
    (tmp_path / "stale-sync-blocked").write_text(old[:8], encoding="utf-8")

    assert _round(tmp_path, rig) == "started=1"
    assert f"rig sync skipped: the rig moved from {old[:8]}" in _log(tmp_path)
    assert not (tmp_path / "stale-sync-blocked").exists()


def test_no_refusal_starts_the_loop_without_a_sync(tmp_path: pathlib.Path) -> None:
    """A loop that did not refuse is restarted exactly as before, with no sync."""
    _origin, rig = _origin_and_rig(tmp_path)
    (tmp_path / "follow.jsonl").write_text('{"event_type": "loop.cycle"}\n', encoding="utf-8")

    assert _round(tmp_path, rig) == "started=1"
    assert "rig sync" not in _log(tmp_path)
