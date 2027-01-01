"""A loop stop line names who asked for the stop (issue #5553, DEL-R48, LOG-R26)."""

from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING

import pytest

from dev_org.core.board.loop import loop_lock, stop_request
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.entries.commands.interrupt import interrupt
from dev_org.entries.commands.work import loop_stop_reason
from dev_org.foundation.state import forms
from dev_org.service.journal.sinks.records import log_record_for
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def marker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A stop marker of this test's own, and no request remembered from another test."""
    path = tmp_path / "loop-stop"
    monkeypatch.setattr(loop_control, "STOP_MARKER", path)
    monkeypatch.setattr(loop_control, "_SEEN_REQUEST", {})
    return path


def _asked(path: Path) -> tuple[object, object]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("asker"), data.get("by")


def test_every_writer_of_the_stop_marker_records_who_asked(marker: Path, tmp_path: Path) -> None:
    loop_control.write_loop_stop_request("dev-org restart")
    assert _asked(marker) == ("test", "dev-org restart")
    interrupt(argparse.Namespace())
    assert _asked(marker) == ("test", "dev-org interrupt")
    loop_lock.write("1.0.0", root=tmp_path, pid=1001)
    assert loop_lock.stop(root=tmp_path, pid_exists=lambda _p: True, start_ticks=lambda _p: None)
    assert _asked(forms.loop_stop_path(tmp_path)) == ("test", "dev-org stop")
    # Outside a test, the operator's commands name the operator and any other program itself.
    assert stop_request.asker_for("dev-org stop", env={}) == "operator"
    assert stop_request.asker_for("dev-org upgrade", env={}) == "dev-org upgrade"


def _stopped_after_marker(marker: Path) -> dict[str, object]:
    """Run a real loop that the marker stops, and return its ``loop.stopped`` payload."""
    events: list[tuple[str, dict[str, object]]] = []
    loop = BoardLoop(
        fetch=list,
        deliver=lambda _issue: None,
        on_event=lambda e, p: events.append((e, p)),
        stop_requested=lambda: "a request" if marker.exists() else None,
    )
    reasons = loop_stop_reason.StopReasons(loop, loop.on_event, requester=loop_control.stop_requester)
    reasons.run(lambda: loop.run(max_cycles=3, interval_s=0))
    [payload] = [payload for name, payload in events if name == loop_stop_reason.STOPPED_EVENT]
    return payload


def _log_text(payload: dict[str, object]) -> str:
    record: dict[str, object] = {
        "event_type": "loop.stopped",
        "occurred_at": "2026-12-28T09:26:10+00:00",
        "payload": payload,
    }
    translated = log_record_for(record)
    assert translated is not None
    return translated.text


def test_the_loop_stopped_record_and_its_log_line_name_who_asked(marker: Path) -> None:
    loop_control.write_loop_stop_request("dev-org stop")
    payload = _stopped_after_marker(marker)
    assert payload["reason"] == "stop marker"
    requested_by = payload["requested_by"]
    assert isinstance(requested_by, dict)
    assert requested_by["asker"] == "test"
    assert requested_by["by"] == "dev-org stop"
    assert _log_text(payload) == "stop marker, asked by a test with dev-org stop"
    operator = {**payload, "requested_by": {**requested_by, "asker": "operator"}}
    assert _log_text(operator) == "stop marker, asked by the operator with dev-org stop"


def test_a_marker_that_names_nobody_reads_as_unknown(marker: Path) -> None:
    marker.write_text("", encoding="utf-8")
    payload = _stopped_after_marker(marker)
    requested_by = payload["requested_by"]
    assert isinstance(requested_by, dict)
    assert requested_by["asker"] == "unknown"
    assert _log_text(payload) == "stop marker, asked by someone unknown"
    # The old marker, a bare time, and one that names only a program are no operator either.
    assert stop_request.requester("2026-12-10T01:00:00+00:00")["asker"] == "unknown"
    assert stop_request.requester(json.dumps({"by": "dev-org stop"}))["asker"] == "unknown"
