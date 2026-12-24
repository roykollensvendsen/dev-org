"""The scenario run's adapters live in a folder of their own (issue #3797)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from dev_org import scenario_wiring
from dev_org.gateway import scenario_board, scenario_watch
from dev_org.gateway.scenario import board, watch

GATEWAY = Path(__file__).resolve().parent.parent / "src" / "dev_org" / "gateway"


def _class_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {node.name for node in tree.body if isinstance(node, ast.ClassDef)}


def test_the_two_adapters_are_defined_in_the_scenario_folder() -> None:
    assert board.GhScenarioBoard.__module__ == "dev_org.gateway.scenario.board"
    assert watch.GhCaseWatch.__module__ == "dev_org.gateway.scenario.watch"


def _imported_from(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}


def test_the_wiring_builds_the_adapters_from_the_scenario_folder() -> None:
    sources = _imported_from(Path(scenario_wiring.__file__))
    assert "dev_org.gateway.scenario.board" in sources
    assert "dev_org.gateway.scenario.watch" in sources
    assert "dev_org.gateway.scenario_board" not in sources
    assert "dev_org.gateway.scenario_watch" not in sources


def test_the_old_addresses_only_re_export_the_moved_names() -> None:
    assert scenario_board.GhScenarioBoard is board.GhScenarioBoard
    assert scenario_watch.GhCaseWatch is watch.GhCaseWatch
    assert not _class_names(GATEWAY / "scenario_board.py")
    assert not _class_names(GATEWAY / "scenario_watch.py")


def test_a_patch_through_the_old_address_reaches_the_moved_board(monkeypatch) -> None:
    """The reset tests patch ``shutil.which`` through the old name; the moved board must see it."""
    monkeypatch.setattr(scenario_board.shutil, "which", lambda _name: None)
    with pytest.raises(RuntimeError, match="gh is not installed"):
        board.GhScenarioBoard("owner/test-project")


def test_the_gateway_guide_names_the_scenario_folder() -> None:
    guide = (GATEWAY / "AGENTS.md").read_text(encoding="utf-8")
    assert "- `scenario/`:" in guide
