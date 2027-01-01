"""``dev-org stop <issue>`` ends with what still needs the operator (issue #6603, CLI-R25).

The stop reads the count the way ``dev-org answer`` and ``dev-org status`` do,
counts the issue it just stopped once, and says "unknown" rather than 0 when
the board cannot be read (BOX-R6).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import attempt_records, cli, cli_view
from dev_org.commands import status, stop_issue
from dev_org.gateway.local import LocalBoard

if TYPE_CHECKING:
    import pathlib

    import pytest


def _home(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    """A fresh home with issue 17 running, and no board folder for the card."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.delenv("DEVORG_BOARD_DIR", raising=False)
    place = attempt_records.state_dir()
    attempt_records.save_attempts(place, {"17": {"phase": "running", "attempt": 1, "commits": 1}})


def _folder_board(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    """A folder board the hub reads: issue 17 running, and issue 23 asking the operator."""
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path / "config" / "dev-org"))
    board_dir = tmp_path / "board"
    board = LocalBoard(str(board_dir))
    rows = (("17", "The stopped slice", ["ready"]), ("23", "Asks a question", ["needs:human"]))
    for number, title, labels in rows:
        row = {"external_id": number, "internal_id": number, "title": title, "state": "Open"}
        board.save_issue(number, {**row, "labels": labels, "body": ""})
    config = tmp_path / "config" / "dev-org" / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(f'[project]\nrepository = "local:{board_dir}"\n', encoding="utf-8")


def test_a_stop_ends_on_the_count_with_the_stopped_issue_in_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With one other issue waiting, ``dev-org stop 17`` ends on ``2 need you now``."""
    _home(monkeypatch, tmp_path)
    _folder_board(monkeypatch, tmp_path)
    monkeypatch.setattr(status, "_attempt_of", lambda _log, _number: None)
    assert cli.main(["stop", "17"]) == 0
    last = capsys.readouterr().out.splitlines()[-1]
    assert last == "2 need you now"
    assert last == cli_view.needs_you_line(2)


def test_a_stop_counts_the_stopped_issue_once_when_the_board_has_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: pathlib.Path
) -> None:
    """A board that already lists the stopped issue as needing you does not count it twice."""
    _home(monkeypatch, tmp_path)
    monkeypatch.setattr(status, "needs_you_numbers", lambda: frozenset({"17"}))
    assert cli.main(["stop", "17"]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "1 needs you now"


def test_a_stop_whose_count_cannot_be_read_still_stands_and_says_unknown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A lost board leaves the stop standing, exit 0, and the last line says unknown, never 0."""
    _home(monkeypatch, tmp_path)

    def lost(_repo: str) -> list[object]:
        msg = "the board cannot be reached"
        raise OSError(msg)

    monkeypatch.setattr(status, "_board", lost)
    assert cli.main(["stop", "17"]) == 0
    last = capsys.readouterr().out.splitlines()[-1]
    assert last == stop_issue.COUNT_UNKNOWN
    assert "unknown" in last
    assert "0" not in last
    assert attempt_records.load_attempts(attempt_records.state_dir())["17"]["phase"] == "stopped"
