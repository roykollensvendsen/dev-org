"""Pin each acceptance criterion of the requirement-to-epic check (issue #4373).

The feature landed in earlier commits on this branch; this module keeps one
test per numbered acceptance criterion so the delivery keeps a commit of its
own and every criterion maps to a named test.
"""

from __future__ import annotations

import ast
import inspect
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.adapters.gateway.local import LocalBoard, LocalBoardAdapter
from dev_org.core.plan.spec import requirement_epics as check
from dev_org.entries.commands import project as command
from dev_org.service import settings

if TYPE_CHECKING:
    from pathlib import Path
    from types import ModuleType

    import pytest

SPEC = "# ABC\n\n- ABC-R1: starts.\n- ABC-R2: saves.\n- ABC-R3: shares.\n"


def _no_github(name: str) -> str:
    msg = f"the local board must not read {name}"
    raise AssertionError(msg)


def _project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str, LocalBoard]:
    """A specification and a local board whose one epic names ABC-R1 and ABC-R3."""
    spec = tmp_path / "spec.md"
    spec.write_text(SPEC)
    board = LocalBoard(tmp_path / "board")
    board.save_issue(
        "1", {"external_id": "1", "state": "open", "labels": ["type:epic"], "body": "ABC-R1 and ABC-R3"}
    )
    monkeypatch.setattr(settings, "read_key", _no_github)
    return str(spec), f"local:{tmp_path / 'board'}", board


def test_criterion_one_lists_every_requirement_no_epic_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Given the specification's ids and the epics, list each id no epic names."""
    _spec, _repo, board = _project(tmp_path, monkeypatch)
    assert check.uncovered_requirements(SPEC, LocalBoardAdapter(board=board)) == ["ABC-R2"]


def test_criterion_two_the_command_exits_one_then_zero_when_covered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command exits 1 with the uncovered ids, and 0 once every id is covered."""
    spec, repo, board = _project(tmp_path, monkeypatch)
    assert cli.main(["project", "requirements", "--spec", spec, "--repo", repo]) == 1
    assert capsys.readouterr().out.splitlines() == ["ABC-R2"]
    board.save_issue("2", {"external_id": "2", "state": "open", "labels": ["type:epic"], "body": "ABC-R2"})
    assert cli.main(["project", "requirements", "--spec", spec, "--repo", repo]) == 0
    assert "every requirement belongs to an epic" in capsys.readouterr().out


def _imported_modules(module: ModuleType) -> set[str]:
    """Every module a source file names in an import statement."""
    tree = ast.parse(inspect.getsource(module))
    names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    return names | {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}


def test_criterion_three_the_check_reads_epics_through_the_contract_only() -> None:
    """The check and its command reach the epics through the board contract, never a gateway."""
    imported = _imported_modules(check) | _imported_modules(command)
    assert "dev_org.model.contracts.adapter_contracts.board" in imported
    assert not [name for name in imported if name.startswith("dev_org.adapters.gateway")]
