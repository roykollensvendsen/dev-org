"""The quality commands reach the quality area through one door (issue #3916)."""

from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.commands import quality as quality_command
from dev_org.core import quality_door
from dev_org.core.quality import stability

if TYPE_CHECKING:
    import pytest

COMMANDS = Path(__file__).resolve().parents[1] / "src" / "dev_org" / "commands"
DOOR_USERS = ("quality.py", "move.py", "refill_wiring.py")
#: The Quality tab's files that read through the door too (issue #3937), also binding it as ``quality``.
TAB = Path(__file__).resolve().parents[1] / "src" / "dev_org" / "tui" / "quality"
TAB_USERS = ("screen.py", "hotspots.py", "coupling.py")
AREA = "dev_org.core.quality"


def _imported(tree: ast.Module) -> set[str]:
    """Every module a file imports, with ``from a import b`` read as ``a.b``."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        if isinstance(node, ast.ImportFrom) and node.module:
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def _door_names(tree: ast.Module) -> set[str]:
    """Every attribute a file reads off the door, which each command binds as ``quality``."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and _is_door(node.value):
            found.add(node.attr)
    return found


def _is_door(node: ast.expr) -> bool:
    return isinstance(node, ast.Name) and node.id == "quality"


def _tree(name: str) -> ast.Module:
    return ast.parse((COMMANDS / name).read_text(encoding="utf-8"))


def test_the_three_commands_import_only_the_door_from_the_quality_area() -> None:
    for name in DOOR_USERS:
        imported = _imported(_tree(name))
        area = {m for m in imported if m.startswith(AREA + ".")}
        assert area == set(), f"{name} reaches into the quality package: {sorted(area)}"
        assert "dev_org.core.quality_door" in imported, f"{name} does not import the door"


def test_the_door_offers_what_the_commands_call_and_no_others() -> None:
    used: set[str] = set()
    for name in DOOR_USERS:
        used |= _door_names(_tree(name))
    for name in TAB_USERS:
        used |= _door_names(ast.parse((TAB / name).read_text(encoding="utf-8")))
    assert set(quality_door.__all__) == used


def test_quality_json_prints_the_quality_package_document_through_the_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    row = {"module": "tui", "lines": 10, "changes": 3}
    kept: dict[str, Any] = {"commit": "abc", "change_coupling": [], "modules": [row]}
    monkeypatch.setattr(quality_command, "kept_or_measured", lambda _checkout: dict(kept))
    monkeypatch.setattr("dev_org.core.quality.deliveries.recent", lambda: {"tui": {"attempts": 1}})
    monkeypatch.setattr("dev_org.core.quality.delivery_effect.recent", lambda: {"merged": 2})
    monkeypatch.chdir(tmp_path)
    assert quality_command.quality_command(argparse.Namespace(json=True)) == 0
    expected = dict(kept)
    stability.mark_painful(expected)
    expected |= {"deliveries": {"tui": {"attempts": 1}}, "delivery_effect": {"merged": 2}}
    assert json.loads(capsys.readouterr().out) == expected


def test_the_door_reaches_a_function_replaced_in_the_quality_package(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dev_org.core.quality.deliveries.recent", lambda: {"tui": {"attempts": 1}})
    assert quality_door.recent_deliveries() == {"tui": {"attempts": 1}}
