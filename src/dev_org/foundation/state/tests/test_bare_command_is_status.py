"""``dev-org`` with no command prints what ``dev-org status`` prints (CLI-R2, issue #5993).

Both runs go through the real parser and the real overview. The board is a
folder board named by the hub's own settings, so no ``--repo`` is typed, and
the state folder is a temporary one. Only the clock is held, so the two runs
read the same minute.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.adapters.gateway.local import LocalBoard
from dev_org.entries.commands import status as status_module
from dev_org.foundation.state import forms
from dev_org.foundation.state.store import InMemoryStore

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

#: The moment both runs read: 2026-12-30, 10:00 UTC.
NOW = datetime(2026, 12, 30, 10, 0, tzinfo=UTC).astimezone()

#: A log address on a port nobody listens on, so the log store refuses at once.
REFUSED_LOG = "postgresql://nobody@127.0.0.1:1/devorg?connect_timeout=1"


def _folder_board(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A folder board with a ready slice and a question, named as the hub's project."""
    folder = tmp_path / "board"
    board = LocalBoard(str(folder))
    rows = (
        ("31", "Ready slice", ["ready", "prio:2"], "## Expected files\n- src/a.py\n"),
        ("32", "Asks a question", ["needs-human"], ""),
    )
    for number, title, labels, body in rows:
        row = {"external_id": number, "internal_id": number, "title": title, "state": "Open"}
        board.save_issue(number, {**row, "labels": labels, "body": body})
    settings = f'[project]\nrepository = "local:{folder}"\n'
    (forms.config_dir() / "config.toml").write_text(settings, encoding="utf-8")
    monkeypatch.setenv(forms.STATE_DIR_ENV, str(tmp_path / "state"))
    monkeypatch.setattr(status_module, "_now", lambda: NOW)


def _both(capsys: pytest.CaptureFixture[str]) -> tuple[tuple[int, str], tuple[int, str]]:
    """The exit code and stdout of ``dev-org``, then of ``dev-org status``."""
    capsys.readouterr()
    alone = cli.main([])
    alone_out = capsys.readouterr().out
    typed = cli.main(["status"])
    typed_out = capsys.readouterr().out
    return (alone, alone_out), (typed, typed_out)


def test_no_command_prints_what_status_prints_from_a_folder_board(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With the board and the log both read, the two runs agree and exit 0."""
    _folder_board(tmp_path, monkeypatch)
    monkeypatch.setattr(status_module, "_store", InMemoryStore)
    alone, typed = _both(capsys)
    assert alone == typed
    assert alone[0] == 0
    assert "#31 Ready slice" in alone[1]
    assert "#32 Asks a question" in alone[1]


def test_no_command_and_status_both_exit_three_when_the_log_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A log store that refuses the connection: the same view from both, and exit 3 (CLI-R18)."""
    _folder_board(tmp_path, monkeypatch)
    monkeypatch.setenv("DEVORG_PG_DSN", REFUSED_LOG)
    alone, typed = _both(capsys)
    assert alone == typed
    assert alone[0] == 3
    assert alone[1].startswith("LOG DOWN: ")
    assert "#31 Ready slice" in alone[1]
