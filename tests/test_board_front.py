"""The status commands read the board through the core's front door (issue #3509)."""

from __future__ import annotations

import ast
import pathlib
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.adapters.gateway.github_dir import GitHubDirAdapter
from dev_org.adapters.gateway.local import LocalBoardAdapter
from dev_org.core.board.issues import board_front
from dev_org.entries.commands.status import show_object
from dev_org.service import settings
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    import pytest

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"


class _Board:
    def __init__(self, rows: dict[str, dict[str, object]], *, broken: bool = False) -> None:
        self.rows = rows
        self.broken = broken

    def fetch_changes(self) -> list[dict[str, object]]:
        if self.broken:
            msg = "unreadable"
            raise RuntimeError(msg)
        return list(self.rows.values())

    def read_issue(self, external_id: str) -> dict[str, object]:
        return self.rows[external_id]

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.rows[external_id].update(fields)


class _Prs:
    def __init__(self, prs: dict[str, dict[str, object]]) -> None:
        self.prs = prs

    def _all_prs(self) -> dict[str, dict[str, object]]:
        return self.prs

    def read_pr(self, number: str) -> dict[str, object]:
        return self.prs[number]


def _imports(path: pathlib.Path) -> list[str]:
    tree = ast.parse(path.read_text())
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return names


def test_no_status_command_imports_an_adapter() -> None:
    folder = SRC / "entries" / "commands" / "status"
    found = [
        f"{path.name}: {name}"
        for path in sorted(folder.glob("*.py"))
        for name in _imports(path)
        if name.startswith(("dev_org.adapters.gateway", "dev_org.adapters.agents"))
    ]
    assert found == []
    assert "dev_org.core.board.issues" in _imports(folder / "show_object.py")


def test_the_board_front_knows_only_the_core_board_contract() -> None:
    names = _imports(SRC / "core" / "board" / "issues" / "board_front.py")
    reached = [
        name for name in names if name.startswith(("dev_org.adapters.gateway", "dev_org.adapters.agents"))
    ]
    assert reached == []
    assert "dev_org.model.contracts.adapter_contracts.board" in names


def test_a_missing_issue_reads_as_none_and_a_present_one_as_its_row() -> None:
    board = _Board({"7": {"number": 7, "title": "seven"}})
    assert board_front.issue_row(board, "7") == {"number": 7, "title": "seven"}
    assert board_front.issue_row(board, "8") is None


def test_an_unreadable_board_has_no_rows() -> None:
    assert board_front.board_rows(_Board({"1": {"number": 1}})) == [{"number": 1}]
    assert board_front.board_rows(_Board({}, broken=True)) == []


def test_the_pull_request_member_comes_from_the_branch_that_names_the_issue() -> None:
    prs = _Prs(
        {
            "3": {"headRefName": "devorg/9-other", "state": "OPEN"},
            "4": {
                "headRefName": "devorg/12-read-board",
                "state": "MERGED",
                "title": "Read the board",
                "isDraft": False,
                "labels": [{"name": "ready"}],
            },
        }
    )
    member = board_front.pull_request_member(prs, 12)
    assert member is not None
    assert member["number"] == 4
    assert member["branch"] == "devorg/12-read-board"
    assert member["labels"] == ["ready"]
    assert board_front.pull_request_member(prs, 13) is None
    assert board_front.pull_request_member(None, 12) is None


def _shown(row: dict[str, object], *, issue: int, rows: list[dict[str, object]]) -> dict[str, object]:
    return {"row": row, "issue": issue, "rows": rows}


def test_show_reads_a_local_board_through_the_front(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(board_wiring, "show_board", lambda _repo: _Board({"5": {"number": 5}}))
    monkeypatch.setattr(board_wiring, "show_pull_requests", lambda: None)
    monkeypatch.setattr(show_object, "show_object", _shown)
    shown = show_object.issue_object("local:/board", "5")
    assert shown == {"row": {"number": 5}, "issue": 5, "rows": [{"number": 5}]}
    assert show_object.issue_object("local:/board", "6") is None


def test_the_board_wiring_chooses_the_same_adapter_as_before(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    local = board_wiring.show_board(f"local:{tmp_path / 'board'}")
    assert isinstance(local, LocalBoardAdapter)
    pem = tmp_path / "app.pem"
    pem.write_text("unused")
    monkeypatch.setattr(settings, "PEM_FILE", pem)
    monkeypatch.setattr(settings, "read_key", lambda _name: "42")
    github = board_wiring.show_board("owner/repo")
    assert isinstance(github, GitHubAdapter)
    monkeypatch.setattr(settings, "read_key", lambda _name: "")
    assert board_wiring.show_board("owner/repo") is None
    monkeypatch.setenv("DEVORG_GITHUB_DIR", str(tmp_path / "github"))
    assert isinstance(board_wiring.show_pull_requests(), GitHubDirAdapter)
    monkeypatch.delenv("DEVORG_GITHUB_DIR")
    assert board_wiring.show_pull_requests() is None


def test_the_service_builds_no_board_adapter_for_show() -> None:
    tree = ast.parse((SRC / "service" / "loop" / "service.py").read_text())
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert "dev_org.adapters.gateway.local" not in imported
    defined = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    assert not defined & {"show_board", "show_pull_requests"}
    # The folder-backed GitHub adapter stays only for the seamed look, never for show.
    assert "DEVORG_GITHUB_DIR" not in (SRC / "service" / "loop" / "service.py").read_text()
