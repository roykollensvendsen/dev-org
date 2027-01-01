"""The scenario run's adapters live in a folder of their own (issues #3797, #4153)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from dev_org.adapters.gateway.scenario import board, watch
from dev_org.service.board import scenario_wiring

ROOT = Path(__file__).resolve().parents[5]
GATEWAY = ROOT / "src" / "dev_org" / "adapters" / "gateway"
OLD_ADDRESSES = ("dev_org.adapters.gateway.scenario_board", "dev_org.adapters.gateway.scenario_watch")


def test_the_two_adapters_are_defined_in_the_scenario_folder() -> None:
    assert board.GhScenarioBoard.__module__ == "dev_org.adapters.gateway.scenario.board"
    assert watch.GhCaseWatch.__module__ == "dev_org.adapters.gateway.scenario.watch"


def _imported_from(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
    return found


def test_the_wiring_builds_the_adapters_from_the_scenario_folder() -> None:
    sources = _imported_from(Path(scenario_wiring.__file__))
    assert "dev_org.adapters.gateway.scenario.board" in sources
    assert "dev_org.adapters.gateway.scenario.watch" in sources


def _old_address_users(folder: Path) -> list[str]:
    return [
        str(path.relative_to(ROOT))
        for path in sorted(folder.rglob("*.py"))
        if _imported_from(path) & set(OLD_ADDRESSES)
    ]


def test_the_old_addresses_are_gone_and_nothing_imports_them() -> None:
    """Issue #4153: the two re-export modules are deleted, and no code or test names them."""
    assert not (GATEWAY / "scenario_board.py").exists()
    assert not (GATEWAY / "scenario_watch.py").exists()
    assert _old_address_users(ROOT / "src") == []
    assert _old_address_users(ROOT / "tests") == []


def test_a_patch_on_the_board_module_reaches_the_board(monkeypatch: pytest.MonkeyPatch) -> None:
    """The reset tests patch ``shutil.which`` on the module the board really runs from."""
    monkeypatch.setattr("dev_org.adapters.gateway.scenario.board.shutil.which", lambda _name: None)
    with pytest.raises(RuntimeError, match="gh is not installed"):
        board.GhScenarioBoard("owner/test-project")


def test_the_gateway_guide_names_only_the_scenario_folder() -> None:
    guide = (GATEWAY / "AGENTS.md").read_text(encoding="utf-8")
    assert "- `scenario/`:" in guide
    assert "scenario_board.py" not in guide
    assert "scenario_watch.py" not in guide
