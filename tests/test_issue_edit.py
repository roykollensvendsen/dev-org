"""An agent edits an issue's body through dev-org, never GitHub's own tool (issue #5136).

``dev-org issue edit <issue> --body-file FILE`` runs through the real parser
against a board double that keeps what it was told, and once against the
file-based board, so the edit is seen to land and a grammar-broken body is
seen to leave the board as it was.
"""

from __future__ import annotations

import ast
import json
import pathlib
import shutil
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.board.issues import board_front
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    from pathlib import Path

ROOT = pathlib.Path(__file__).resolve().parents[1]

GOOD_BODY = (ROOT / "example" / "issue-body.md").read_text(encoding="utf-8")
BROKEN_BODY = "Just a few words, no sections.\n"


class FakeBoard:
    """A board that holds one issue and keeps every update it was asked for."""

    def __init__(self) -> None:
        self.row: dict[str, object] = {
            "external_id": "17",
            "title": "Edit a body",
            "state": "open",
            "body": "old",
        }
        self.calls: list[tuple[str, dict[str, object]]] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return [self.row]

    def read_issue(self, external_id: str) -> dict[str, object]:
        if external_id != self.row["external_id"]:
            raise KeyError(external_id)
        return dict(self.row)

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.calls.append((external_id, fields))
        self.row.update(fields)


@pytest.fixture
def board(monkeypatch: pytest.MonkeyPatch) -> FakeBoard:
    """The board the command's wiring hands out, swapped for the double."""
    fake = FakeBoard()
    monkeypatch.setattr(board_wiring, "show_board", lambda _repo: fake)
    return fake


def _body_file(tmp_path: Path, text: str) -> str:
    path = tmp_path / "body.md"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_edit_replaces_the_body_and_shows_the_issue_in_its_new_state(
    board: FakeBoard, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["issue", "edit", "17", "--body-file", _body_file(tmp_path, GOOD_BODY)]) == 0

    assert board.calls == [("17", {"body": GOOD_BODY})]
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("edited #17 at ")
    assert lines[1:] == ["#17 Edit a body", f"open, its body now {len(GOOD_BODY.splitlines())} lines"]


def test_a_body_the_grammar_faults_is_refused_with_its_faults_and_nothing_is_written(
    board: FakeBoard, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["issue", "edit", "17", "--body-file", _body_file(tmp_path, BROKEN_BODY)]) == 1

    assert board.calls == []
    out = capsys.readouterr().out
    assert "#17 was not edited" in out
    assert "  no acceptance criteria" in out.splitlines()


def test_an_issue_the_board_lacks_is_named_and_nothing_is_written(board: FakeBoard, tmp_path: Path) -> None:
    assert cli.main(["issue", "edit", "99", "--body-file", _body_file(tmp_path, GOOD_BODY)]) == 1

    assert board.calls == []


def test_the_edit_lands_on_the_file_based_board(tmp_path: Path) -> None:
    shutil.copytree(ROOT / "example" / "show-board", tmp_path / "board")
    argv = [
        "issue",
        "edit",
        "10",
        "--body-file",
        _body_file(tmp_path, GOOD_BODY),
        "--repo",
        f"local:{tmp_path}/board",
    ]

    assert cli.main(argv) == 0

    assert json.loads((tmp_path / "board" / "10.json").read_text(encoding="utf-8"))["body"] == GOOD_BODY


def _imports(path: pathlib.Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]


def test_the_command_reaches_the_board_through_the_core_door_alone() -> None:
    names = _imports(ROOT / "src" / "dev_org" / "entries" / "commands" / "issue_edit.py")

    assert "dev_org.core.board.issues" in names
    assert not [
        name for name in names if name.startswith(("dev_org.adapters.gateway", "dev_org.adapters.agents"))
    ]
    assert board_front.edit_body(FakeBoard(), "17", BROKEN_BODY).faults
