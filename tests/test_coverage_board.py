"""`dev-org coverage` reads a project's epics from its board (issue #4851, epic #4310).

Without ``--epic`` the command reads the open ``type:epic`` issues of the
board through the board contract, and prints what it would print for the same
epics given as files. A board it cannot read ends the command with exit 3,
never a report that every requirement is uncovered. ``--epic`` still reads
only its files. Every test uses the local board, never GitHub.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_org import cli
from dev_org.adapters.gateway.local import LocalBoard
from dev_org.service import settings
from dev_org.service.hosts import board_wiring

SPEC = "# Shed\n\n**ABC-R1.** Take a tool.\n\n**ABC-R2.** See what is late.\n\n**ABC-R3.** Mend.\n"


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str, LocalBoard]:
    """A specification and a local board with one open epic, one slice and one closed epic."""
    spec = tmp_path / "spec.md"
    spec.write_text(SPEC)
    board = LocalBoard(tmp_path / "board")
    board.save_issue(
        "1", {"external_id": "1", "state": "open", "labels": ["type:epic"], "body": "ABC-R1, ABC-R3"}
    )
    board.save_issue("2", {"external_id": "2", "state": "open", "labels": ["type:slice"], "body": "ABC-R2"})
    board.save_issue("3", {"external_id": "3", "state": "Done", "labels": ["type:epic"], "body": "ABC-R2"})

    def no_github(name: str) -> str:
        msg = f"the local board must not read {name}"
        raise AssertionError(msg)

    monkeypatch.setattr(settings, "read_key", no_github)
    monkeypatch.chdir(tmp_path)
    return str(spec), f"local:{tmp_path / 'board'}", board


def test_the_board_gives_the_same_lines_and_exit_as_epic_files(
    project: tuple[str, str, LocalBoard], capsys: pytest.CaptureFixture[str]
) -> None:
    spec, repo, _board = project
    from_board = cli.main(["coverage", "--spec", spec, "--repo", repo])
    board_out = capsys.readouterr().out
    Path("#1").write_text("ABC-R1, ABC-R3", encoding="utf-8")
    from_files = cli.main(["coverage", "--spec", spec, "--epic", "#1"])
    assert board_out == capsys.readouterr().out
    assert from_board == from_files == 1
    assert "ABC-R1: #1" in board_out
    assert "ABC-R2: no epic names it" in board_out


def test_an_unreadable_board_exits_three_in_at_most_three_lines(
    project: tuple[str, str, LocalBoard], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    spec, repo, _board = project
    monkeypatch.setattr(board_wiring, "show_board", lambda _repo: None)
    code = cli.main(["coverage", "--spec", spec, "--repo", repo])
    out, err = capsys.readouterr()
    assert code == 3
    assert "no epic names it" not in out + err
    assert 1 <= len(err.strip().splitlines()) <= 3


def test_epic_files_leave_the_board_alone(
    project: tuple[str, str, LocalBoard], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    spec, repo, _board = project

    def no_board(_repo: str) -> None:
        msg = "--epic must not read the board"
        raise AssertionError(msg)

    monkeypatch.setattr(board_wiring, "show_board", no_board)
    Path("epic.md").write_text("ABC-R1 ABC-R2 ABC-R3", encoding="utf-8")
    assert cli.main(["coverage", "--spec", spec, "--repo", repo, "--epic", "epic.md"]) == 0
    assert "ABC-R2: epic.md" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["coverage", "--help"])
    shown = capsys.readouterr().out
    assert "  dev-org coverage --spec spec\n" in shown
    assert "  dev-org coverage --spec spec --epic epic.md\n" in shown
