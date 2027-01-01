"""``status`` and the voice status tool call a source stale at the same moment (CLI-R17).

Both read the board's last good read and use one threshold, two looks of the
default look interval: 120 seconds. A read 119 seconds old is ``ok`` in both,
one 121 seconds old ``stale`` in both, and the stale board leaves the exit
code of ``status`` at 0.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.adapters.gateway.board_read import kept_copy
from dev_org.entries.commands import status as status_module
from dev_org.entries.voice.look import LookService
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    import pathlib

NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)


@pytest.fixture(autouse=True)
def quiet_board(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty board, a log that answers and a running loop, read at ``NOW``."""
    monkeypatch.setattr(status_module, "_now", NOW.astimezone)
    monkeypatch.setattr(status_module, "_board", lambda _repo: [])
    monkeypatch.setattr(status_module, "_store", object)
    monkeypatch.setattr(status_module, "_attempt_of", lambda _store, _number: None)
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: False))


def _status_board_ok(capsys: pytest.CaptureFixture[str], age_s: float) -> bool:
    """Whether ``status`` lists the board as ok with its kept copy ``age_s`` old; it exits 0."""
    kept_copy.keep([])
    moment = (NOW - timedelta(seconds=age_s)).timestamp()
    os.utime(kept_copy.copy_path(), (moment, moment))
    assert cli.main(["status"]) == 0
    header = next(line for line in capsys.readouterr().out.splitlines() if line.startswith("loop running"))
    return "board" in header


def _voice_board_state(records: pathlib.Path, age_s: float) -> str:
    """The board's state in the voice status answer, its last good read ``age_s`` old."""
    records.mkdir(exist_ok=True)
    read_at = (NOW - timedelta(seconds=age_s)).isoformat()
    sources = {
        "board": {"state": "ok", "read_at": read_at},
        "log": {"state": "ok"},
        "engine": {"state": "ok"},
    }
    (records / "sources.json").write_text(json.dumps(sources))
    answer = LookService(fixture_dir=records, clock=NOW).call("devorg_status", {})
    assert answer["data"]["sources"]["board"]["state"] == answer["sources"]["board"]
    return str(answer["sources"]["board"])


def test_status_and_the_voice_tool_call_the_board_stale_at_the_same_moment(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """119 s: ok in both; 121 s: stale in both, and ``status`` still exits 0."""
    assert _status_board_ok(capsys, 119)
    assert _voice_board_state(tmp_path / "records", 119) == "ok"
    assert not _status_board_ok(capsys, 121)
    assert _voice_board_state(tmp_path / "records", 121) == "stale"
