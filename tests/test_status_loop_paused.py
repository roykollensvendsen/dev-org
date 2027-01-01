"""``dev-org status`` says that the loop is paused, since when and why (CLI-R17, issue #5664).

Each test drives the command itself over real lock, stop and trace files in
the test's own folders; only the board and the durable log are replaced.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest

from dev_org import cli
from dev_org.core.board.loop import loop_handover, loop_pause
from dev_org.entries.cli import cli_view
from dev_org.entries.commands import status as status_module
from dev_org.foundation.state import forms
from dev_org.service import settings
from dev_org.service.loop import loop_control

PAUSED_AT = datetime.now(UTC) - timedelta(minutes=20)
NO_CREDIT: dict[str, object] = {"reason": "no_credit", "error": "insufficient balance", "resumes": None}


@pytest.fixture(autouse=True)
def quiet_world(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty board and an empty durable log, so only the loop can raise an alarm."""
    monkeypatch.setattr(status_module, "_board", lambda _repo: [])
    monkeypatch.setattr(status_module, "_store", object)


def _event(kind: str, at: datetime, payload: dict[str, object] | None = None) -> None:
    """Append one event to the trace the loop writes."""
    record = {
        "event_type": kind,
        "source": "dev-org-loop",
        "occurred_at": at.isoformat(),
        "payload": payload or {},
    }
    with (settings.CONFIG_DIR / "follow.jsonl").open("a", encoding="utf-8") as trace:
        trace.write(json.dumps(record) + "\n")


def _pause(payload: dict[str, object] = NO_CREDIT) -> None:
    _event("loop.paused", PAUSED_AT, payload)


def _status(capsys: pytest.CaptureFixture[str]) -> list[str]:
    """The lines ``dev-org status`` prints."""
    capsys.readouterr()  # what an earlier command said
    assert cli.main(["status"]) == 0
    return capsys.readouterr().out.splitlines()


def _killed_loop() -> None:
    """Leave the lock of a loop that was killed while it picked work."""
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        assert loop_handover.claim(pid=process.pid) is None
    finally:
        process.kill()
        process.wait()


def test_a_standing_pause_is_shown_with_its_time_and_cause(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Also when later events, over several read chunks, stand after the pause."""
    monkeypatch.setattr(loop_pause, "_CHUNK_BYTES", 50)
    _event("loop.started", PAUSED_AT - timedelta(hours=1))
    _pause()
    _event("loop.skipped", PAUSED_AT + timedelta(minutes=1), {"reason": "it names loop.resumed"})
    lines = _status(capsys)
    assert lines[0].startswith("LOOP PAUSED: ")
    since = lines.index(f"loop paused since {cli_view.clock(PAUSED_AT)}:")
    assert since == 2
    assert lines[since + 1] == "no credit at the model provider"


def test_the_json_document_carries_the_pause(capsys: pytest.CaptureFixture[str]) -> None:
    _pause()
    assert cli.main(["status", "--json"]) == 0
    loop = json.loads(capsys.readouterr().out)["loop"]
    assert loop["state"] == "paused"
    assert loop["cause"] == "no credit at the model provider"


def test_a_cause_without_words_of_its_own_is_told_as_the_pause_tells_it(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _pause({"reason": "not_set_up", "found": "no key file\nin the folder"})
    assert _status(capsys)[3] == "no key file in the folder"


@pytest.mark.parametrize("ending", ["loop.resumed", "loop.started", "loop.stopping"])
def test_a_lifted_pause_is_no_longer_shown(ending: str, capsys: pytest.CaptureFixture[str]) -> None:
    _pause()
    _event(ending, PAUSED_AT + timedelta(minutes=5))
    lines = _status(capsys)
    assert lines[0] == "0 need you"
    assert lines[2].startswith("loop running")


def test_a_new_loop_ends_the_pause_of_one_that_was_killed(capsys: pytest.CaptureFixture[str]) -> None:
    """A killed loop writes no end to its pause, and the new one's lock shows it took over."""
    _pause()
    assert loop_handover.claim(pid=os.getpid()) is None
    assert _status(capsys)[2].startswith("loop running")
    _event("loop.paused", datetime.now(UTC) + timedelta(seconds=1), NO_CREDIT)
    assert _status(capsys)[2].startswith("loop paused since ")


def test_lost_and_stopped_go_before_an_old_pause(capsys: pytest.CaptureFixture[str]) -> None:
    """Lost first, then stopped: as it is asked, and once the loop has obeyed."""
    _pause()
    _killed_loop()
    assert _status(capsys)[0].startswith("LOOP LOST: ")
    assert cli.main(["stop"]) == 0
    assert _status(capsys)[0].startswith("loop stopped: ")
    loop_control.STOP_MARKER.unlink()
    (forms.state_dir() / "loops" / "picker.json").unlink()
    assert _status(capsys)[0].startswith("loop stopped: ")
    _event("loop.stopping", datetime.now(UTC))
    assert _status(capsys)[0].startswith("loop stopped: ")
