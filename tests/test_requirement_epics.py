"""Every requirement of a project's specification belongs to an epic (issue #4373).

A small made-up specification names three requirements; the epics on a
stand-in board name two of them, and the check lists the third.
"""

from __future__ import annotations

import ast
import inspect
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.adapters.gateway.local import LocalBoard
from dev_org.core.plan.spec import requirement_epics as check
from dev_org.core.plan.spec.requirement_epics import (
    epic_bodies,
    requirement_ids,
    uncovered,
    uncovered_requirements,
)
from dev_org.entries.commands import project as command
from dev_org.model.contracts.adapter_contracts.board import BoardAdapter
from dev_org.service import settings

if TYPE_CHECKING:
    from pathlib import Path
    from types import ModuleType

SPEC = """# ABC specification

ABC-R1: the app starts.
ABC-R2: the app saves a note.
ABC-R3: the app shares a note. See also ABC-R1.
"""


class _Board:
    """A board behind the board contract, holding issues as listed rows."""

    def __init__(
        self, rows: list[dict[str, object]], full: dict[str, dict[str, object]] | None = None
    ) -> None:
        self.rows = rows
        self.full = full or {}
        self.read: list[str] = []
        self.written: list[str] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return self.rows

    def read_issue(self, external_id: str) -> dict[str, object]:
        self.read.append(external_id)
        return self.full[external_id]

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.written.append(f"{external_id} {fields}")


def _epic(number: str, body: str) -> dict[str, object]:
    return {"external_id": number, "labels": ["type:epic"], "body": body}


def test_the_check_lists_the_requirement_no_epic_names() -> None:
    board = _Board(
        [
            _epic("1", "Covers ABC-R1 and ABC-R3."),
            {"external_id": "2", "labels": ["type:slice"], "body": "Part of epic #1\n\nABC-R2"},
            _epic("3", "ABC-R10 is another project's id"),
        ]
    )
    assert isinstance(board, BoardAdapter)
    assert uncovered_requirements(SPEC, board) == ["ABC-R2"]
    assert board.written == []


def test_every_requirement_covered_leaves_nothing() -> None:
    board = _Board([_epic("1", "ABC-R1, ABC-R2"), _epic("2", "- ABC-R3")])
    assert uncovered_requirements(SPEC, board) == []


def test_ids_are_found_once_in_order() -> None:
    assert requirement_ids(SPEC) == ["ABC-R1", "ABC-R2", "ABC-R3"]
    assert requirement_ids("xABC-R1 ABC-R12x") == []


def test_a_longer_id_does_not_cover_a_shorter_one() -> None:
    assert uncovered(["ABC-R1"], ["ABC-R10"]) == ["ABC-R1"]


def test_a_listing_without_labels_reads_the_issue_through_the_contract() -> None:
    board = _Board(
        [{"external_id": "7", "body": "ABC-R1"}],
        full={"7": _epic("7", "ABC-R1")},
    )
    assert epic_bodies(board) == ["ABC-R1"]
    assert board.read == ["7"]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str, LocalBoard]:
    """A made-up specification and a local board whose one epic names ABC-R1 and ABC-R3."""
    spec = tmp_path / "spec.md"
    spec.write_text(SPEC)
    board = LocalBoard(tmp_path / "board")
    board.save_issue(
        "1", {"external_id": "1", "state": "open", "labels": ["type:epic"], "body": "ABC-R1 and ABC-R3"}
    )

    def no_github(name: str) -> str:
        msg = f"the local board must not read {name}"
        raise AssertionError(msg)

    monkeypatch.setattr(settings, "read_key", no_github)
    return str(spec), f"local:{tmp_path / 'board'}", board


def test_the_command_exits_one_and_lists_the_uncovered_ids(
    project: tuple[str, str, LocalBoard], capsys: pytest.CaptureFixture[str]
) -> None:
    spec, repo, _board = project
    code = cli.main(["project", "requirements", "--spec", spec, "--repo", repo])
    assert code == 1
    assert capsys.readouterr().out.splitlines() == ["ABC-R2"]


def test_the_command_exits_zero_when_every_requirement_is_covered(
    project: tuple[str, str, LocalBoard], capsys: pytest.CaptureFixture[str]
) -> None:
    spec, repo, board = project
    board.save_issue("2", {"external_id": "2", "state": "open", "labels": ["type:epic"], "body": "ABC-R2"})
    code = cli.main(["project", "requirements", "--spec", spec, "--repo", repo])
    assert code == 0
    assert "every requirement belongs to an epic" in capsys.readouterr().out


def _imported_modules(module: ModuleType) -> set[str]:
    """Every module a source file names in an import statement."""
    tree = ast.parse(inspect.getsource(module))
    names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    return names | {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}


def test_the_check_and_its_command_reach_the_epics_through_the_contract_only() -> None:
    imported = _imported_modules(check) | _imported_modules(command)
    assert "dev_org.model.contracts.adapter_contracts.board" in imported
    assert not [name for name in imported if name.startswith("dev_org.adapters.gateway")]


def test_the_command_without_a_specification_is_typed_wrongly(project: tuple[str, str, LocalBoard]) -> None:
    _spec, repo, _board = project
    assert cli.main(["project", "requirements", "--repo", repo]) == 2
