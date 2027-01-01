"""Issue #6640: a pause the night watch honours, for planned work.

``dev-org pause --reason TEXT`` stops the loop and writes a pause record; while
it exists the watch's ``ensure_loop_healthy`` starts no loop and logs
``paused: <reason>`` once a round. ``dev-org resume`` removes it, so the next
round starts the loop. The tests run the watch's own function, cut from
``scripts/night-watch.sh``, against throwaway state.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import subprocess

import pytest

from dev_org import cli
from dev_org.entries.cli import cli_view
from dev_org.entries.commands.status import gather
from dev_org.foundation.state import forms
from dev_org.model.machines import hub_checks
from dev_org.service.loop import loop_control
from dev_org.service.loop.loop_control import pause as loop_pause

ROOT = pathlib.Path(__file__).resolve().parent.parent
WATCH = ROOT / "scripts" / "night-watch.sh"

#: The watch's parts around the loop check, replaced so a round never starts a real loop.
STUBS = (
    'log() { printf "%s\\n" "$*" >>"$LOG"; }\n'
    "stop_lingering_loop() { :; }\nloop_running() { return 1; }\n"
    "stale_sync_before_start() { return 0; }\n"
    'start_loop_without_stepping_on_live_delivery() { log "loop started"; }\n'
)


@pytest.fixture(autouse=True)
def _throwaway_state(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    """Point every state path at a fresh folder, with a hub whose checks all hold."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("DEVORG_STATE_DIR", raising=False)
    monkeypatch.setattr(loop_control, "STOP_MARKER", tmp_path / "state" / "dev-org" / "loop-stop")
    monkeypatch.setattr(hub_checks, "first_missing", lambda _facts: None)


def _run_state() -> str:
    """The loop's stored run state, ``running`` or ``stopped``."""
    record = json.loads((forms.state_dir() / "loop-state.json").read_text(encoding="utf-8"))
    return str(record["state"])


def _ensure_loop_healthy() -> str:
    """The watch's own ``ensure_loop_healthy``, as the script defines it."""
    pattern = re.compile(r"^ensure_loop_healthy\(\) \{\n.*?^\}\n", re.DOTALL | re.MULTILINE)
    found = pattern.search(WATCH.read_text(encoding="utf-8"))
    assert found is not None
    return found.group(0)


def _watch_rounds(tmp_path: pathlib.Path, rounds: int) -> list[str]:
    """Run the watch's loop check ``rounds`` times in throwaway state; the log's lines."""
    log = tmp_path / "night-watch.log"
    calls = "ensure_loop_healthy\n" * rounds
    shell = f'LOG="{log}"\n{STUBS}. "{ROOT}/scripts/night-watch-pause.sh"\n{_ensure_loop_healthy()}{calls}'
    env = {**os.environ, "XDG_STATE_HOME": str(tmp_path / "state")}
    subprocess.run(["bash", "-c", shell], env=env, capture_output=True, text=True, timeout=30, check=True)
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def test_a_paused_loop_is_not_started_and_each_round_logs_the_reason(tmp_path: pathlib.Path) -> None:
    """AC1: after ``dev-org pause`` the loop is stopped and the watch starts none."""
    assert cli.main(["pause", "--reason", 'move the "folders" (ADR-DEV-047)']) == 0
    assert _run_state() == "stopped"
    assert loop_control.STOP_MARKER.exists()
    reason = 'move the \\"folders\\" (ADR-DEV-047)'
    assert _watch_rounds(tmp_path, rounds=2) == [f"paused: {reason}", f"paused: {reason}"]


def test_the_watch_script_loads_the_pause_check() -> None:
    """AC1: the real watch sources the pause check, so a round honours it."""
    assert '. "$SCRIPT_DIR/night-watch-pause.sh"' in WATCH.read_text(encoding="utf-8")


def test_a_pause_without_a_reason_is_refused(tmp_path: pathlib.Path) -> None:
    """AC1: the pause says why, so a blank reason writes nothing."""
    assert loop_pause.pause(argparse.Namespace(reason="  ")) == 2
    assert loop_pause.read_pause() is None
    assert _watch_rounds(tmp_path, rounds=1) == ["loop started"]


def test_a_damaged_pause_record_still_holds_the_loop_off(tmp_path: pathlib.Path) -> None:
    """AC1: a record that cannot be read still pauses, for a reason the watch and status call unknown."""
    place = forms.loop_pause_path()
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_text("not json\n", encoding="utf-8")
    assert _watch_rounds(tmp_path, rounds=1) == ["paused: reason unknown"]
    held = loop_pause.read_pause()
    assert held is not None
    assert held.reason == "reason unknown"


def test_status_shows_the_pause_and_its_reason_while_it_lasts() -> None:
    """AC2: the status header names the pause, its reason, and the command that lifts it."""
    assert cli.main(["pause", "--reason", "folder move"]) == 0
    lines = cli_view.header(gather.stopped_loop(), [])
    assert lines[1:] == ["paused: folder move", "  dev-org resume"]
    assert lines[0].startswith("loop stopped at ")
    assert cli.main(["resume"]) == 0
    assert cli_view.header(gather.stopped_loop(), [])[1:] == ["  dev-org start"]


def test_resume_lifts_the_pause_so_the_next_round_starts_the_loop(tmp_path: pathlib.Path) -> None:
    """AC2: ``dev-org resume`` removes the record and the loop runs again."""
    assert cli.main(["pause", "--reason", "folder move"]) == 0
    assert cli.main(["resume"]) == 0
    assert loop_pause.read_pause() is None
    assert _run_state() == "running"
    assert _watch_rounds(tmp_path, rounds=1) == ["loop started"]


def test_resume_without_a_pause_changes_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    """AC2: with no pause there is nothing to lift, so the loop is not started."""
    assert cli.main(["resume"]) == 0
    assert "the loop is not paused; nothing changed" in capsys.readouterr().out
    assert not (forms.state_dir() / "loop-state.json").exists()
