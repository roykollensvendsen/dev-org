"""Every refusal a command gives is at most three lines on stderr (CLI-R7, issue #6037).

``tests/test_error_three_lines.py`` measures each refusal the shared error
module can build. This test runs the commands themselves, through the real
parser and handlers, for each refusal shape: an issue the board does not
hold, an issue not clear to deliver, a log store that cannot be read, and a
caller who may not read. Every run is a clean room (``tests/clean_room.py``)
with a folder board in its temporary folder, so neither GitHub nor the
operator's log is touched.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from tests import clean_room as room

from dev_org import cli
from dev_org.adapters.gateway.local import LocalBoard
from dev_org.foundation.state.models import Event
from dev_org.service.delivery import steer
from dev_org.service.loop.cli_errors import Exit

if TYPE_CHECKING:
    from pathlib import Path

MAX_LINES = 3

#: The task whose transcript the caller asks for.
TASK = "t-GH-6037"

#: ``dev-org session`` for the task, asked as an actor with no issued token.
SESSION = ["session", "--task", TASK, "--actor", "roy", "--org", "o-1", "--project", "p-1"]

#: An open issue on the folder board that is not labelled ready.
NOT_READY = "32"

#: The moment the task's session started.
STARTED = datetime(2026, 12, 30, 10, 0, tzinfo=UTC)


@dataclass(frozen=True)
class Refusal:
    """One refused command line, the exit code it carries, and what it reads."""

    shape: str
    argv: list[str]
    exit_code: Exit
    board: bool = False
    log_read: bool = False

    def typed(self, board: str) -> list[str]:
        """The arguments as typed, aimed at the folder board when the command reads one."""
        return [*self.argv, "--repo", board] if self.board else list(self.argv)


REFUSALS = [
    Refusal("an unknown issue", ["deliver", "99999"], Exit.FAILED, board=True),
    Refusal("a state that does not allow it", ["deliver", NOT_READY], Exit.FAILED, board=True),
    Refusal("a log store that cannot be read", SESSION, Exit.UNREACHABLE),
    Refusal("a caller who may not read", SESSION, Exit.NOT_ALLOWED, log_read=True),
]


@pytest.fixture
def board(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> str:
    """Enter the clean room and return the ``--repo`` of its folder board."""
    room.enter(monkeypatch, tmp_path)
    folder = tmp_path / "board"
    row = {"external_id": NOT_READY, "internal_id": NOT_READY, "title": "Not ready", "state": "Open"}
    LocalBoard(str(folder)).save_issue(NOT_READY, {**row, "labels": [], "body": ""})
    return f"local:{folder}"


def _started() -> list[Event]:
    """The task's ``session.started`` event, as a readable log would hold it."""
    started = Event(
        id="ev-6037",
        event_type="session.started",
        organization_id="o-1",
        project_id="p-1",
        task_id=TASK,
        source="acp",
        occurred_at=STARTED,
        recorded_at=STARTED,
        payload={"engine_session_id": "ses_6037"},
    )
    return [started]


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, list[str]]:
    """Run ``dev-org <argv>`` in this process; its exit code and its stderr lines."""
    capsys.readouterr()
    code = cli.main(argv)
    return code, capsys.readouterr().err.splitlines()


def _check(argv: list[str], lines: list[str]) -> None:
    """Fail when stderr runs past three lines, naming the command and its arguments."""
    command = " ".join(["dev-org", *argv])
    assert len(lines) <= MAX_LINES, f"{command} printed {len(lines)} lines on stderr: {lines}"


@pytest.mark.parametrize("refusal", REFUSALS, ids=[refusal.shape for refusal in REFUSALS])
def test_each_refusal_shape_prints_at_most_three_lines_on_stderr(
    refusal: Refusal, board: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criteria 1 and 3: the real command is refused in its own code, in three lines at most."""
    if refusal.log_read:
        monkeypatch.setattr(steer, "durable_task_events", lambda _task: _started())
    argv = refusal.typed(board)
    code, lines = _run(argv, capsys)
    assert code == refusal.exit_code, f"dev-org {' '.join(argv)} exited {code}: {lines}"
    assert lines[0].startswith("error:"), lines
    _check(argv, lines)


def _four_lines(_args: object) -> int:
    """A handler that prints one line too many, as a careless refusal would."""
    sys.stderr.write("error: one\n  why: two\n  next: three\n  and: four\n")
    return int(Exit.FAILED)


def test_a_four_line_error_fails_naming_the_command_and_its_arguments(
    board: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: a refusal of four lines fails the check, which names what was typed."""
    monkeypatch.setitem(vars(cli)["_HANDLER"], "deliver", _four_lines)
    argv = ["deliver", "99999", "--repo", board]
    _code, lines = _run(argv, capsys)
    with pytest.raises(AssertionError) as failed:
        _check(argv, lines)
    assert str(failed.value).startswith(f"dev-org deliver 99999 --repo {board} printed 4 lines on stderr")


def test_the_runs_meet_only_the_folder_board_and_the_rooms_log(board: str, tmp_path: Path) -> None:
    """Criterion 3: each board read is the temporary folder board, and the log nobody serves."""
    assert board == f"local:{tmp_path / 'board'}"
    assert os.environ["DEVORG_PG_DSN"] == room.UNREACHABLE_LOG
    assert os.environ["HOME"] == str(tmp_path / "home")
    typed = [refusal.typed(board) for refusal in REFUSALS]
    assert all("--repo" not in argv or argv[-1] == board for argv in typed)
