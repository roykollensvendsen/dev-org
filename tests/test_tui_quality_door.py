"""The terminal view's Quality tab reads its measures through the quality door (issue #3937)."""

from __future__ import annotations

import ast
import copy
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from rich.console import Console

from dev_org.core import quality_door
from dev_org.core.quality import groom, stability
from dev_org.tui.quality import coupling, hotspots, screen
from dev_org.tui.tests.test_tui_quality_modules import DOC as KEPT_DOC

if TYPE_CHECKING:
    import pytest

TUI = Path(__file__).resolve().parents[1] / "src" / "dev_org" / "tui"
AREA = "dev_org.core.quality"
DOOR = "dev_org.core.quality_door"


def _tab_files() -> list[Path]:
    """The Quality tab's own code, and the view's real-world filler the issue names."""
    files = [p for p in sorted((TUI / "quality").rglob("*.py")) if "tests" not in p.parts]
    return [*files, TUI / "real_world.py"]


def _imported(tree: ast.Module) -> set[str]:
    """Every module a file imports, with ``from a import b`` read as ``a.b``."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        if isinstance(node, ast.ImportFrom) and node.module:
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def _door_reads(tree: ast.Module) -> set[str]:
    """Every name read off the door, which each tab file binds as ``quality``."""
    return {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "quality"
    }


def test_the_quality_tab_imports_only_the_quality_door() -> None:
    reads: set[str] = set()
    for path in _tab_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imported = _imported(tree)
        inside = {m for m in imported if m == AREA or m.startswith(AREA + ".")}
        assert inside == set(), f"{path.name} reaches into the quality package: {sorted(inside)}"
        if DOOR in imported:
            reads |= _door_reads(tree)
    assert reads, "no file of the Quality tab reads through the door"
    assert reads <= set(quality_door.__all__), sorted(reads - set(quality_door.__all__))


def _plain(*parts: Any) -> str:
    console = Console(width=200, record=True, color_system=None)
    for part in parts:
        console.print(part)
    return console.export_text()


def _drawn(doc: dict[str, Any]) -> str:
    """Everything the Hotspots and Coupling views draw for ``doc``, as plain text."""
    hot = [(key, [cell.plain for cell in cells]) for key, cells in hotspots.rows(copy.deepcopy(doc))]
    near = [(key, [cell.plain for cell in cells]) for key, cells in coupling.rows(copy.deepcopy(doc))]
    return _plain(
        repr(hot), repr(near), coupling.title(doc), coupling.note(doc), coupling.explain(doc),
        repr(screen.dev_orgs_own(doc)),
    )  # fmt: skip


def _straight_to_the_package() -> SimpleNamespace:
    """The names the tab read off the quality package before the door, bound as it bound them."""
    return SimpleNamespace(
        coupling_hotspots=stability.coupling_hotspots,
        finding_count=groom.finding_count,
        hotspots=groom.hotspots,
        source_root=groom.source_root,
        PYTHON_SOURCE_ROOT=groom.PYTHON_SOURCE_ROOT,
    )


def test_the_quality_tab_draws_the_same_through_the_door(monkeypatch: pytest.MonkeyPatch) -> None:
    doc = copy.deepcopy(KEPT_DOC)
    through_door = _drawn(doc)
    old = _straight_to_the_package()
    for module in (hotspots, coupling, screen):
        monkeypatch.setattr(module, "quality", old)
    assert _drawn(doc) == through_door
    assert "Top:" in through_door or coupling.EMPTY in through_door
