"""The status, health and show commands reach the board through core doors (issue #3713).

The doors are ``core.status_door`` for status and health and
``core.board_front`` for show. These tests pin that every read of the board
these commands make passes through one of them, and that no file of theirs
imports the gateway, so a shortcut cannot come back unnoticed.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

from dev_org.core.board.issues import board_front, status_door
from dev_org.entries.commands.status import gather, health_gather, show_object
from dev_org.model.board.board import BoardIssue
from dev_org.service.hosts import board_wiring

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
COMMANDS = ("gather.py", "health_gather.py", "show_gather.py", "show_object.py")
DOORS = ("board/issues/status_door.py", "board/issues/board_front.py")


def _imported(path: pathlib.Path) -> list[str]:
    """Every module ``path`` imports, also inside a function."""
    names: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return names


def _gateway_imports(path: pathlib.Path) -> list[str]:
    return [name for name in _imported(path) if name.startswith("dev_org.adapters.gateway")]


@pytest.mark.parametrize("name", DOORS)
def test_each_board_door_depends_on_no_gateway_module(name: str) -> None:
    assert _gateway_imports(SRC / "core" / name) == []


@pytest.mark.parametrize("name", COMMANDS)
def test_the_status_health_and_show_commands_import_no_gateway_module(name: str) -> None:
    assert _gateway_imports(SRC / "entries" / "commands" / "status" / name) == []


def test_status_and_health_read_open_issues_only_through_the_status_door(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Replacing the door changes what both gatherers read, so no other path reads the board."""
    issue = BoardIssue(external_id="5", title="through the door")
    asked: list[str] = []

    def door(_read: object, repo: str) -> list[BoardIssue]:
        asked.append(repo)
        return [issue]

    monkeypatch.setattr(board_wiring, "fetch_open_issues", None)
    monkeypatch.setattr(status_door, "open_issues", door)
    for module in (gather, health_gather):
        assert vars(module)["_board"]("o/n") == [issue]
    assert asked == ["o/n", "o/n"]


def test_show_reads_its_issue_row_only_through_the_board_front(monkeypatch: pytest.MonkeyPatch) -> None:
    """The board the wiring chose is handed to the front, and the front's answer is the row."""
    chosen = object()
    asked: list[tuple[object, str]] = []

    def front(board: object, number: str) -> dict[str, object]:
        asked.append((board, number))
        return {"number": number}

    monkeypatch.setattr(board_wiring, "show_board", lambda _repo: chosen)
    monkeypatch.setattr(board_front, "issue_row", front)
    assert vars(show_object)["_board_row"]("o/n", "9") == {"number": "9"}
    assert asked == [(chosen, "9")]
