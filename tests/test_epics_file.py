"""The epics-file command: file a new project's epics once, after a yes (GH-4339).

The project-start skill writes a project's epics and the owner approves them;
filing them by hand can double them when a session stops and starts again, and
it skips the board contract. These tests pin that the command reads one
Markdown file of epics, prints what it would file and changes nothing without
``--yes``, files each epic through the board contract on a yes, and skips and
names an epic whose title is already open so a second run files nothing new.
They run against the local file board.
"""

from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING

from dev_org import board_wiring, cli
from dev_org.commands import epics_file
from dev_org.completion import COMMAND_HELP, COMMAND_OPTIONS

if TYPE_CHECKING:
    import pathlib

EPICS = """## Epic: A borrower takes and returns a tool

Outcome: a borrower can take and return a tool from the fixed list.

Done when:
- R1, R2 and R3 pass.

## Epic: The keeper sees what is late

Outcome: the keeper sees what is late.

Done when:
- R4 and R5 pass.
"""


def _args(**overrides: object) -> argparse.Namespace:
    """A namespace the epics-file handler reads, with the default fields."""
    base: dict[str, object] = {"file": None, "repo": "", "yes": False, "json": False}
    base.update(overrides)
    return argparse.Namespace(**base)


def _write_epics(directory: pathlib.Path, text: str = EPICS) -> pathlib.Path:
    """Write the epics Markdown file a test reads, and return its path."""
    path = directory / "epics.md"
    path.write_text(text, encoding="utf-8")
    return path


def _board(directory: pathlib.Path) -> object:
    """The local board at a directory, behind the wiring the command uses."""
    return board_wiring.show_board(f"local:{directory}")


class TestReadEpics:
    """One ``## Epic:`` heading per epic, its outcome and its done-when."""

    def test_parses_each_epic_title_and_body(self, tmp_path: pathlib.Path) -> None:
        epics = epics_file.read_epics(_write_epics(tmp_path))
        assert [epic.title for epic in epics] == [
            "A borrower takes and returns a tool",
            "The keeper sees what is late",
        ]
        assert "R3 pass" in epics[0].body
        assert "R5 pass" in epics[1].body

    def test_a_file_without_headings_has_no_epics(self, tmp_path: pathlib.Path) -> None:
        path = _write_epics(tmp_path, "Just some words, no epic headings.")
        assert epics_file.read_epics(path) == ()


class TestDryRun:
    """Without --yes the command only prints what it would file."""

    def test_dry_run_changes_nothing_and_names_the_plan(
        self, tmp_path: pathlib.Path, capsys: object
    ) -> None:
        epics = _write_epics(tmp_path)
        board_dir = tmp_path / "board"
        args = _args(file=str(epics), repo=f"local:{board_dir}")
        assert epics_file.epics_file(args) == 0
        out = capsys.readouterr().out  # type: ignore[attr-defined]
        assert "would file 2 epics" in out
        assert "A borrower takes and returns a tool" in out
        assert not list(board_dir.glob("*.json"))

    def test_dry_run_names_an_open_epic_as_skipped(
        self, tmp_path: pathlib.Path, capsys: object
    ) -> None:
        board_dir = tmp_path / "board"
        _board(board_dir).create_issue(  # type: ignore[attr-defined]
            title="The keeper sees what is late", body="already filed", labels=("type:epic",), milestone=None
        )
        epics = _write_epics(tmp_path)
        args = _args(file=str(epics), repo=f"local:{board_dir}")
        assert epics_file.epics_file(args) == 0
        out = capsys.readouterr().out  # type: ignore[attr-defined]
        assert "would file 1 epic" in out
        assert "already open, skipped" in out
        assert len(list(board_dir.glob("*.json"))) == 1


class TestFileOnYes:
    """With --yes each epic is filed through the board contract, once."""

    def test_yes_files_each_epic_with_the_epic_label(self, tmp_path: pathlib.Path) -> None:
        epics = _write_epics(tmp_path)
        board_dir = tmp_path / "board"
        board = _board(board_dir)
        args = _args(file=str(epics), repo=f"local:{board_dir}", yes=True)
        assert epics_file.epics_file(args) == 0
        issues = board.fetch_changes()  # type: ignore[attr-defined]
        assert {issue["title"] for issue in issues} == {
            "A borrower takes and returns a tool",
            "The keeper sees what is late",
        }
        for issue in issues:
            assert "type:epic" in list(issue["labels"])

    def test_a_second_run_files_nothing_new(self, tmp_path: pathlib.Path) -> None:
        epics = _write_epics(tmp_path)
        board_dir = tmp_path / "board"
        board = _board(board_dir)
        first = _args(file=str(epics), repo=f"local:{board_dir}", yes=True)
        second = _args(file=str(epics), repo=f"local:{board_dir}", yes=True)
        assert epics_file.epics_file(first) == 0
        assert epics_file.epics_file(second) == 0
        assert len(board.fetch_changes()) == 2  # type: ignore[attr-defined]

    def test_an_open_epic_is_skipped_and_named(
        self, tmp_path: pathlib.Path, capsys: object
    ) -> None:
        board_dir = tmp_path / "board"
        _board(board_dir).create_issue(  # type: ignore[attr-defined]
            title="The keeper sees what is late", body="already filed", labels=("type:epic",), milestone=None
        )
        epics = _write_epics(tmp_path)
        args = _args(file=str(epics), repo=f"local:{board_dir}", yes=True)
        assert epics_file.epics_file(args) == 0
        out = capsys.readouterr().out  # type: ignore[attr-defined]
        assert "filed 1 epic" in out
        assert "already open, skipped" in out
        assert "The keeper sees what is late" in out
        titles = {issue["title"] for issue in _board(board_dir).fetch_changes()}  # type: ignore[attr-defined]
        assert "A borrower takes and returns a tool" in titles


class TestJson:
    """--json prints one document with the epics filed and the ones skipped."""

    def test_json_names_filed_and_skipped(self, tmp_path: pathlib.Path, capsys: object) -> None:
        board_dir = tmp_path / "board"
        _board(board_dir).create_issue(  # type: ignore[attr-defined]
            title="The keeper sees what is late", body="already filed", labels=("type:epic",), milestone=None
        )
        epics = _write_epics(tmp_path)
        args = _args(file=str(epics), repo=f"local:{board_dir}", yes=True, json=True)
        assert epics_file.epics_file(args) == 0
        report = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
        assert report["filed"] == ["A borrower takes and returns a tool"]
        assert report["skipped"] == ["The keeper sees what is late"]


class TestListedCommand:
    """The command is registered and documented (GH-4339 criterion 3)."""

    def test_the_command_is_registered(self) -> None:
        assert "epics-file" in cli.COMMANDS
        assert "epics-file" in COMMAND_HELP
        flags = tuple(flag for option in COMMAND_OPTIONS["epics-file"] for flag in option.flags)
        assert "--yes" in flags
        assert "--json" in flags
