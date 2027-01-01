"""CLI-R28: a command that cannot act in the present state changes nothing and exits 1.

Issue #6085 names two such calls, run here through ``cli.main`` as the
operator types them. ``dev-org stop <issue>`` on an issue with no running
attempt must exit 1, not 0 or 3, and write no event to the log.
``dev-org approve <issue>`` with no split proposal waiting must exit 1 and
change no label and no comment on the board. Both errors carry one ``why:``
line and exactly one ``next:`` step (CLI-R7).

The board folder, the log and the state folder are those of
``src/dev_org/core/observe/log/log/tests/test_cli_not_possible_exits_one.py``; only the approve's board is
replaced, by its recording double, because no folder board takes writes.
"""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.adapters.gateway.board_dir import BOARD_DIR_ENV
from dev_org.core.observe.log.log.tests.test_cli_not_possible_exits_one import (
    ISSUE,
    RecordingBoard,
    _seed_state_and_log,
    _snapshot,
    _write_board,
)
from dev_org.entries.commands import approve as approve_command
from dev_org.model.contracts.adapter_contracts.engine import ATTEMPT_ENV

if TYPE_CHECKING:
    import pathlib


@pytest.fixture
def folders(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, pathlib.Path]:
    """A board folder, a log with one record, and a state folder with a finished attempt."""
    found = {name: tmp_path / name for name in ("board", "log", "state")}
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(found["state"]))
    monkeypatch.setenv("DEVORG_LOG_DIR", str(found["log"]))
    monkeypatch.setenv(BOARD_DIR_ENV, str(found["board"]))
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    _write_board(found["board"])
    _seed_state_and_log(found["log"])
    return found


def _lines_starting(text: str, prefix: str) -> list[str]:
    """The lines of ``text`` that begin with ``prefix``, once leading blanks are dropped."""
    return [line.strip() for line in text.splitlines() if line.strip().startswith(prefix)]


def _assert_why_and_one_next(said: str) -> None:
    """AC3: the error says why on its ``why:`` line and gives one ``next:`` step."""
    whys = _lines_starting(said, "why:")
    assert len(whys) == 1, said
    assert len(whys[0]) > len("why:"), said
    assert _lines_starting(said, "next:") == [f"next: dev-org show {ISSUE}"], said


def _refusal(capsys: pytest.CaptureFixture[str]) -> str:
    """What the refused command printed on stderr; stdout stays empty."""
    captured = capsys.readouterr()
    assert captured.out == ""
    return captured.err


def test_stopping_an_issue_that_is_not_running_exits_1(
    folders: dict[str, pathlib.Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1 and AC3: exit 1, no event in the log, nothing else changed, and why plus one next."""
    log_before = _snapshot(folders["log"])
    everything_before = _snapshot(*folders.values())

    assert cli.main(["stop", str(ISSUE)]) == 1

    assert _snapshot(folders["log"]) == log_before, "a refused stop wrote an event"
    assert _snapshot(*folders.values()) == everything_before, "a refused stop changed a file"
    said = _refusal(capsys)
    assert f"#{ISSUE} has no attempt running" in said
    _assert_why_and_one_next(said)


def test_approving_with_nothing_to_approve_exits_1(
    folders: dict[str, pathlib.Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2 and AC3: exit 1, no label or comment written, nothing else changed, and why plus one next."""
    board = RecordingBoard()
    issue_before = copy.deepcopy(board.issue)
    monkeypatch.setattr(approve_command, "_board_for", lambda _repo: board)
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _command: False)
    before = _snapshot(*folders.values())

    assert cli.main(["approve", str(ISSUE)]) == 1

    assert board.writes == [], "a refused approve wrote to the board"
    assert board.issue == issue_before, "a refused approve changed the issue's labels"
    assert _snapshot(*folders.values()) == before, "a refused approve changed a file"
    said = _refusal(capsys)
    assert f"#{ISSUE} cannot be approved" in said
    _assert_why_and_one_next(said)
