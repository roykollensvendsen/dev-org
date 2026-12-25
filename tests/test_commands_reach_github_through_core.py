"""Every command reaches GitHub through a core door, never the gateway (issue #4148).

Epic #3322 wants the interfaces to reach the core only through its doors.
Issue #4148 was written when the commands still held 61 imports straight into
the gateway; other slices removed them all. These tests pin that end state:
no command file imports the gateway, the quality measure counts no shortcut
in any interface module, and the board door the issue asked for is
``dev_org.core.board_front``, which knows only the core's board contract.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org import quality_reading
from dev_org.core import quality_door as quality
from dev_org.core.quality import shortcuts
from dev_org.core.quality.measure import module_of, target_module

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "dev_org"
COMMANDS = SOURCE / "commands"


def _imports(path: pathlib.Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return names


def _gateway_imports(path: pathlib.Path) -> list[str]:
    return [name for name in _imports(path) if name.startswith("dev_org.gateway")]


def test_no_command_file_imports_the_gateway() -> None:
    files = sorted(COMMANDS.rglob("*.py"))
    found = {str(path.relative_to(ROOT)): _gateway_imports(path) for path in files}
    assert files
    assert {path: names for path, names in found.items() if names} == {}


def test_the_merge_and_status_commands_read_github_through_core_doors() -> None:
    assert "dev_org.core.merge_door" in _imports(COMMANDS / "merge.py")
    assert "dev_org.core" in _imports(COMMANDS / "status" / "gather.py")


def test_the_board_door_knows_only_the_core_board_contract() -> None:
    names = _imports(SOURCE / "core" / "board_front.py")
    assert _gateway_imports(SOURCE / "core" / "board_front.py") == []
    assert "dev_org.core.adapter_contracts.board" in names


def _all_shortcut_lines() -> list[dict[str, object]]:
    adapter = quality_reading.adapter_for(ROOT)
    profile = quality.load_profile(ROOT)
    paths = list(adapter.files(SOURCE))
    module = {path: module_of(path.relative_to(SOURCE), profile) for path in paths}
    layer = {mod: profile.layer_of(mod) for mod in set(module.values())}

    def target(name: str) -> str | None:
        return target_module(name, set(layer), profile)

    hits: list[dict[str, object]] = []
    for path, mod in module.items():
        hits.extend(shortcuts.found_in(adapter.read(SOURCE, path), mod, target, layer))
    return hits


def test_the_quality_measure_counts_no_shortcut_in_any_interface() -> None:
    assert _all_shortcut_lines() == []
