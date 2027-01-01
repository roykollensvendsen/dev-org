"""``dev-org`` alone is ``dev-org status``: same text, same exit code (CLI-R2).

Each test runs the real parser and the real status command twice on one
fixture, once with no command and once with ``status`` typed, and compares
what the two print and return. The board, the log and the clock are held at
the status command's seams, so both runs read the same deterministic view.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from tests.narrow_records import StatusOnly

from dev_org import cli
from dev_org.entries.cli.cli_shell import Exit
from dev_org.entries.commands import status as status_module
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from dev_org.foundation.state.models import Task

#: The moment both runs read the view.
NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)


class _LogDown(StatusOnly):
    """A log that opens but whose connection drops on the first read."""

    def all_tasks(self) -> list[Task]:
        """The read the overview makes first, refused by the network."""
        msg = "connection to the log store was reset"
        raise ConnectionResetError(msg)


def _fixture(monkeypatch: pytest.MonkeyPatch, store: StatusOnly) -> None:
    """One board with one ready issue, the given log, and a fixed clock."""
    issue = BoardIssue(
        external_id="12",
        title="An empty cart says so",
        labels=frozenset({"ready", "prio:2"}),
        body="## Expected files\n\n- src/shop/cart.py\n",
    )
    monkeypatch.setattr(status_module, "_board", lambda _repo: [issue])
    monkeypatch.setattr(status_module, "_store", lambda: store)
    monkeypatch.setattr(status_module, "_now", lambda: NOW)


def _both(capsys: pytest.CaptureFixture[str]) -> tuple[tuple[int, str], tuple[int, str]]:
    """Exit code and stdout of ``dev-org``, then of ``dev-org status``."""
    alone = cli.main([])
    alone_out = capsys.readouterr().out
    typed = cli.main(["status"])
    typed_out = capsys.readouterr().out
    return (alone, alone_out), (typed, typed_out)


def test_no_command_prints_the_same_text_as_status(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 1: on one fixture, the two print the same page on stdout."""
    _fixture(monkeypatch, StatusOnly())
    (_, alone_out), (_, typed_out) = _both(capsys)
    assert alone_out == typed_out
    assert "NEXT" in alone_out


@pytest.mark.parametrize(
    ("store", "code"),
    [
        pytest.param(StatusOnly(), Exit.OK, id="log-read"),
        pytest.param(_LogDown(), Exit.UNREACHABLE, id="log-unreadable"),
    ],
)
def test_no_command_gives_the_same_exit_code_as_status(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    store: StatusOnly,
    code: Exit,
) -> None:
    """Criterion 2: the same code, 0 when the log reads and 3 when it cannot."""
    _fixture(monkeypatch, store)
    (alone, alone_out), (typed, typed_out) = _both(capsys)
    assert alone == typed == code
    assert alone_out == typed_out
