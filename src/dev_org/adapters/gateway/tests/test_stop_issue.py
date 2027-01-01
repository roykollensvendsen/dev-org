"""Stopping one issue ends its running attempt once (issue #2170).

The stop reaches its board and clock only through the contracts its wiring
fills in, so it runs on stand-ins with no gateway module loaded (issue #3549).
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import pathlib
import subprocess
import sys
from datetime import UTC, datetime
from typing import Any, ClassVar

import pytest

from dev_org import cli
from dev_org.adapters.gateway.board_dir import BoardDirError
from dev_org.entries.commands import status
from dev_org.entries.commands.stop import stop_issue, stop_issue_wiring
from dev_org.model.board.board_states import BoardWriteError
from dev_org.service.delivery import attempt_records
from dev_org.service.hosts import workspace_wiring

# Run in a fresh interpreter that refuses every gateway import, then stop issue 17
# on a stand-in board and clock, and print what the stop did.
_STOP_WITHOUT_GATEWAY = """
import importlib.abc, json, sys
from datetime import datetime, timezone

class _NoGateway(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name == "dev_org.adapters.gateway" or name.startswith("dev_org.adapters.gateway."):
            raise ImportError("gateway refused: " + name)
        return None

sys.meta_path.insert(0, _NoGateway())
from dev_org.entries.commands.stop import stop_issue

class Board:
    cards = []
    def write_card(self, number, column, now):
        self.cards.append([number, column, now])

class Clock:
    def now(self):
        return datetime(2026, 12, 24, 9, 30, tzinfo=timezone.utc)

state = stop_issue.state_dir()
stop_issue.save_attempts(state, {"17": {"phase": "running", "attempt": 1, "commits": 2}})
seams = stop_issue.StopSeams(board=Board(), clock=Clock())
code = stop_issue.stop_issue(None, number=17, seams=seams)
print(json.dumps({
    "code": code,
    "cards": Board.cards,
    "phase": stop_issue.load_attempts(state)["17"]["phase"],
    "gateway": sorted(m for m in sys.modules if m.startswith("dev_org.adapters.gateway")),
    "attempts": sorted(m for m in sys.modules if m.startswith("dev_org.service.delivery.attempts")),
}))
"""


class _FakeLog:
    """A test double for the log store: it keeps every record it is given."""

    appended: ClassVar[list[Any]] = []

    def __init__(self, place: str, *, clock: object) -> None:
        del place, clock

    def append(self, record: Any) -> Any:
        _FakeLog.appended.append(record)
        return record


def _store(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> dict[str, dict[str, Any]]:
    """An attempts store held in memory, with one running attempt for issue 17."""
    attempts: dict[str, dict[str, Any]] = {"17": {"phase": "running", "attempt": 2, "commits": 3}}
    saved: list[dict[str, dict[str, Any]]] = []
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(stop_issue, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(stop_issue, "load_attempts", lambda _place: attempts)
    monkeypatch.setattr(stop_issue, "save_attempts", lambda _place, data: saved.append(data))
    monkeypatch.setattr(stop_issue, "FileLogStore", _FakeLog)
    monkeypatch.delenv(stop_issue_wiring.BOARD_DIR_ENV, raising=False)
    # The closing count of what needs you (CLI-R25) never reads the real board here.
    monkeypatch.setattr(status, "issue_now", lambda _n: status.IssueNow(lines=[], needs_you=0))
    _FakeLog.appended = []
    return attempts


def test_stopping_an_issue_ends_its_attempt_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org stop 17`` records one end, and a second stop finds nothing running."""
    attempts = _store(monkeypatch, tmp_path)
    assert cli.main(["stop", "17"]) == 0
    assert len(_FakeLog.appended) == 1
    record = _FakeLog.appended[0]
    assert record.event_type == "delivery.finished"
    assert record.payload["reason"] == "stopped_by_operator"
    assert attempts["17"]["phase"] == "stopped"
    assert cli.main(["stop", "17"]) == 1
    assert len(_FakeLog.appended) == 1
    assert "has no attempt running" in capsys.readouterr().err


def test_a_stop_runs_on_a_stand_in_board_and_clock_with_no_gateway_loaded(tmp_path: pathlib.Path) -> None:
    """The stop moves the card on a stand-in board, with every gateway import refused."""
    env = {
        **os.environ,
        "HOME": str(tmp_path / "home"),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
        "DEVORG_LOG_DIR": str(tmp_path / "log"),
    }
    done = subprocess.run(
        [sys.executable, "-c", _STOP_WITHOUT_GATEWAY], env=env, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout.strip().splitlines()[-1])
    assert seen["code"] == 0
    assert seen["cards"] == [[17, "Needs you", "? stopped by you at 09:30"]]
    assert seen["phase"] == "stopped"
    assert seen["gateway"] == []
    # The stored attempts come from their own module, so no engine run or board loop is loaded (issue #4489).
    assert seen["attempts"] == []


def test_a_stop_ends_an_attempt_stored_before_the_file_had_its_own_module(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """``dev-org stop 17`` reads an older ``attempts.json`` and changes only the phase (issue #4489)."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.delenv(stop_issue_wiring.BOARD_DIR_ENV, raising=False)
    monkeypatch.setattr(status, "issue_now", lambda _n: status.IssueNow(lines=[], needs_you=0))
    stored = attempt_records.state_dir() / "attempts.json"
    stored.parent.mkdir(parents=True)
    # Written out as text, the way the attempts package left it, so no code of today shapes it.
    before = """{
  "17": {
    "attempt": 2,
    "branch": "devorg/17-a-slice",
    "commits": 3,
    "phase": "engine",
    "started_at": "2026-12-24T09:00:00+00:00"
  }
}
"""
    stored.write_text(before, encoding="utf-8")
    assert cli.main(["stop", "17"]) == 0
    assert stored.read_text(encoding="utf-8") == before.replace('"engine"', '"stopped"')


def test_the_stop_command_imports_nothing_from_the_attempts_package() -> None:
    """The stop names ``dev_org.service.delivery.attempt_records`` for the stored attempts, never ``dev_org.service.delivery.attempts``."""
    command = _imported_modules(pathlib.Path(stop_issue.__file__))
    assert "dev_org.service.delivery.attempt_records" in command
    assert not [
        name
        for name in command
        if name == "dev_org.service.delivery.attempts"
        or name.startswith("dev_org.service.delivery.attempts.")
    ]


def test_the_wiring_tells_a_board_folder_failure_as_the_core_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A broken board folder reaches the command as ``BoardWriteError``, not ``BoardDirError``."""
    folder = tmp_path / "board"
    folder.mkdir()
    (folder / "project.json").write_text("not json", encoding="utf-8")
    monkeypatch.setenv(stop_issue_wiring.BOARD_DIR_ENV, str(folder))
    board = stop_issue_wiring.seams().board
    assert board is not None
    with pytest.raises(BoardWriteError, match="cannot be read") as caught:
        board.write_card(17, "Needs you", "? stopped by you at 09:30")
    assert not isinstance(caught.value, BoardDirError)
    assert isinstance(caught.value.__cause__, BoardDirError)


def _imported_modules(path: pathlib.Path) -> set[str]:
    """Every module a source file names in an ``import`` or ``from ... import``."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
        elif isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
    return names


def test_the_stop_command_imports_nothing_from_the_gateway() -> None:
    """The command and its wiring name no gateway module; the composition root does (issue #3530)."""
    command = _imported_modules(pathlib.Path(stop_issue.__file__))
    wiring = _imported_modules(pathlib.Path(stop_issue_wiring.__file__))
    root = _imported_modules(pathlib.Path(workspace_wiring.__file__))
    assert not [name for name in command | wiring if name.startswith("dev_org.adapters.gateway")]
    assert "dev_org.adapters.gateway.board_dir" in root


class _RefusingBoard:
    """A stand-in board whose every card move is refused with the core's error."""

    def write_card(self, number: int, column: str, now: str) -> None:
        del column, now
        message = f"card {number} refused"
        raise BoardWriteError(message)


class _FixedClock:
    def now(self) -> datetime:
        return datetime(2026, 12, 24, 9, 30, tzinfo=UTC)


def test_a_refused_card_move_is_reported_and_the_stop_still_ends(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A board refusal told as ``BoardWriteError`` is reported, and the attempt still stops."""
    attempts = _store(monkeypatch, tmp_path)
    seams = stop_issue.StopSeams(board=_RefusingBoard(), clock=_FixedClock())
    assert stop_issue.stop_issue(argparse.Namespace(issue="17"), number=17, seams=seams) == 0
    assert attempts["17"]["phase"] == "stopped"
    assert "the board could not be written: card 17 refused" in capsys.readouterr().out


def test_the_wiring_builds_a_board_only_when_a_folder_is_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """No board folder setting gives no board; a set one gives the folder's cards."""
    monkeypatch.delenv(stop_issue_wiring.BOARD_DIR_ENV, raising=False)
    assert stop_issue_wiring.seams().board is None
    monkeypatch.setenv(stop_issue_wiring.BOARD_DIR_ENV, str(tmp_path / "board"))
    assert stop_issue_wiring.seams().board is not None
