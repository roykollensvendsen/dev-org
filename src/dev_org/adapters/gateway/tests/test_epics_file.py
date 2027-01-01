"""A new project's epics are shown first and filed once, after a yes (issue #4339)."""

from __future__ import annotations

import argparse
import json
import pathlib
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.local import LocalBoard, LocalBoardAdapter
from dev_org.entries.commands import epics_file

if TYPE_CHECKING:
    import pytest

EPICS = """# Epics

## Epic: Players can sign up
Outcome: a player makes an account.
Done when: a new player can log in.

## Epic: Scores are kept
Outcome: each game's score is stored.
Done when: the score list shows the last game.
"""


def _run(tmp_path: pathlib.Path, *, yes: bool, as_json: bool = False) -> int:
    path = tmp_path / "epics.md"
    path.write_text(EPICS, encoding="utf-8")
    args = argparse.Namespace(file=str(path), repo=f"local:{tmp_path / 'board'}", yes=yes, json=as_json)
    return epics_file.epics_file(args)


def _board(tmp_path: pathlib.Path) -> LocalBoard:
    return LocalBoard(tmp_path / "board")


def test_without_yes_only_shows_and_files_nothing(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(tmp_path, yes=False) == 0
    out = capsys.readouterr().out
    assert "would file: Players can sign up" in out
    assert "would file: Scores are kept" in out
    assert _board(tmp_path).list_issues() == []


def test_yes_files_each_epic_once_and_a_second_run_files_nothing(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _run(tmp_path, yes=True)
    issues = _board(tmp_path).list_issues()
    assert sorted(str(issue["title"]) for issue in issues) == ["Players can sign up", "Scores are kept"]
    assert all(issue["labels"] == ["type:epic"] for issue in issues)
    assert "Done when: a new player can log in." in str(issues[0]["body"])
    capsys.readouterr()
    _run(tmp_path, yes=True)
    assert len(_board(tmp_path).list_issues()) == 2
    assert "skipped, already open: Scores are kept" in capsys.readouterr().out


def test_json_names_the_filed_and_the_skipped_epics(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    LocalBoardAdapter(board=_board(tmp_path)).create_issue(
        title="Scores are kept", body="", labels=("type:epic",), milestone=None
    )
    _run(tmp_path, yes=True, as_json=True)
    document = json.loads(capsys.readouterr().out)
    assert document["schema"] == "dev-org.epics-file.v1"
    assert [epic["title"] for epic in document["filed"]] == ["Players can sign up"]
    assert [epic["title"] for epic in document["skipped"]] == ["Scores are kept"]


def test_the_command_is_listed_in_the_documented_commands() -> None:
    root = pathlib.Path(__file__).resolve().parents[5]
    assert "`dev-org epics-file FILE`" in (root / "docs/reference/commands.md").read_text(encoding="utf-8")
    assert "epics-file" in (root / "src/dev_org/cli.py").read_text(encoding="utf-8")
