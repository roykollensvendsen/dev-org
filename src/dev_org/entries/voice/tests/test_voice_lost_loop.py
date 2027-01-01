"""A spoken overview says first that a lost loop is not running (VOICE-R35).

A loop that ended without anyone asking it to stop leaves its picking lease
behind, naming a process that is gone. ``dev-org status`` reads that as a
lost loop; these tests carry the same reading into the ``say`` of
``devorg_status``, so the alarm cannot drop out of the overview unnoticed.
A loop the operator stopped is never read out as lost.

Everything is recorded: the lease, the trace, a stop request and a copy of
the reference fixture live in the test's own folder. No live log, no tmux
and no process of the operator is read.
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
from datetime import datetime
from typing import TYPE_CHECKING, Any

from dev_org.core.board.loop import loop_handover
from dev_org.entries.commands import status as status_package
from dev_org.entries.commands.status import gather
from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.say import build_say
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    import pytest

ROOT_DIR = pathlib.Path(__file__).resolve().parents[5]
FIXTURE = ROOT_DIR / "example" / "shop"
CLOCK = datetime.fromisoformat("2026-12-02T08:31:00+00:00")
LAST_LOOP_EVENT = "2026-12-02T08:30:30+00:00"
ALARM = "The loop is not running."
#: Above the largest pid Linux hands out (2**22), so no process can hold it.
GONE_PID = 2**22 + 1


def _record_lease(state: pathlib.Path, trace: pathlib.Path, pid: int = GONE_PID) -> None:
    """A picking lease naming ``pid`` (by default a gone process), and the loop's last event."""
    loops = state / "loops"
    loops.mkdir(parents=True, exist_ok=True)
    ticks = 1 if pid == GONE_PID else None
    lease = {"pid": pid, "start_ticks": ticks, "role": "picker", "started_at": "2026-12-02T08:00:00+00:00"}
    (loops / "picker.json").write_text(json.dumps(lease), encoding="utf-8")
    event = {"source": loop_handover.LOOP_SOURCE, "event_type": "loop.tick", "occurred_at": LAST_LOOP_EVENT}
    trace.write_text(json.dumps(event) + "\n", encoding="utf-8")


def _recorded_seams(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> pathlib.Path:
    """Point the state folder, stop marker, trace, clock, board and log at the test."""
    state = tmp_path / "state"
    trace = tmp_path / "follow.jsonl"
    monkeypatch.setenv("DEVORG_STATE_DIR", str(state))
    monkeypatch.setattr(loop_control, "STOP_MARKER", state / "loop-stop")
    monkeypatch.setattr(gather, "_trace", lambda: trace)
    monkeypatch.setattr(status_package, "_now", lambda: CLOCK)
    monkeypatch.setattr(status_package, "_board", lambda _repo: [])
    monkeypatch.setattr(status_package, "_store", lambda: None)
    _record_lease(state, trace)
    return state


def _overview_say(tmp_path: pathlib.Path) -> str:
    """The ``say`` of ``devorg_status``, built as the plug-in builds it, with the loop status reads."""
    loop = status_package.read_overview([], repo="owner/repo").loop
    at = loop.at.isoformat() if loop.at is not None else None
    records = tmp_path / "records"
    shutil.copytree(FIXTURE, records)
    loop_record: dict[str, Any] = json.loads((records / "loop.json").read_text())
    loop_record.update(state=loop.state, at=at, since=at)
    (records / "loop.json").write_text(json.dumps(loop_record), encoding="utf-8")
    answer = LookService(fixture_dir=records).call("devorg_status", {})
    return build_say(answer)


def test_a_lost_loop_opens_the_spoken_overview(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A lease naming a gone process and no stop asked: the alarm comes first."""
    _recorded_seams(monkeypatch, tmp_path)
    say = _overview_say(tmp_path)
    assert say.startswith(f"{ALARM} It ended 30 seconds ago without being stopped.")


def test_a_stopped_loop_is_not_read_out_as_lost(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The operator asked for the stop: the overview says stopped, never lost."""
    state = _recorded_seams(monkeypatch, tmp_path)
    (state / "loop-stop").write_text(json.dumps({"by": "operator"}), encoding="utf-8")
    say = _overview_say(tmp_path)
    assert not say.startswith(ALARM)
    assert say.startswith("The loop is stopped, as you asked")


def test_a_running_loop_is_not_read_out_as_lost(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The lease names a process that still runs: the overview never opens with the alarm."""
    state = _recorded_seams(monkeypatch, tmp_path)
    _record_lease(state, tmp_path / "follow.jsonl", pid=os.getpid())
    assert status_package.read_overview([], repo="owner/repo").loop.state == "running"
    say = _overview_say(tmp_path)
    assert not say.startswith(ALARM)
