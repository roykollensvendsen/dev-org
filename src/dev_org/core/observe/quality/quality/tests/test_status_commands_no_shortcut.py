"""The status, health and show commands reach GitHub only through the core (issue #3981).

Epic #3322 wants no interface to import an adapter directly. These tests pin
the status commands' folder at none: no file in it imports the gateway or the
agents, and the quality document's ``shortcut_lines`` for its module is empty.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org import quality_reading
from dev_org.core import quality_door as quality
from dev_org.core.quality import shortcuts
from dev_org.core.quality.measure import module_of, target_module

ROOT = pathlib.Path(__file__).resolve().parents[5]
SOURCE = ROOT / "src" / "dev_org"
STATUS = SOURCE / "commands" / "status"
MODULE = "commands.status"


def _imports(path: pathlib.Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    froms = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    return names + froms


def _adapter_imports(path: pathlib.Path) -> list[str]:
    names = [name for name in _imports(path) if name.startswith("dev_org.")]
    return [name for name in names if name.split(".")[1] in shortcuts.ADAPTERS]


def test_no_status_command_file_imports_the_gateway_or_the_agents() -> None:
    files = sorted(STATUS.glob("*.py"))
    found = {str(path.relative_to(ROOT)): _adapter_imports(path) for path in files}
    assert files
    assert not {path: names for path, names in found.items() if names}


def _from_dev_org(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    nodes = [node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module == "dev_org"]
    return {alias.name for node in nodes for alias in node.names}


def test_the_status_gatherers_take_github_through_the_board_wiring() -> None:
    # The board reader comes from the wiring that builds it (issue #4490),
    # not through the whole service.
    for name in ("gather.py", "health_gather.py"):
        assert "board_wiring" in _from_dev_org(STATUS / name), name
    # The show gatherer opens the log through its own door (issue #4060) and
    # asks GitHub through the service layer's gh_app_run wiring.
    assert "gh_app_run" in _from_dev_org(STATUS / "show_gather.py")


def _shortcut_lines() -> list[dict[str, object]]:
    adapter = quality_reading.adapter_for(ROOT)
    profile = quality.load_profile(ROOT)
    paths = list(adapter.files(SOURCE))
    known = {module_of(path.relative_to(SOURCE), profile) for path in paths}
    layer = {mod: profile.layer_of(mod) for mod in known}

    def target(name: str) -> str | None:
        return target_module(name, known, profile)

    mine = [path for path in paths if module_of(path.relative_to(SOURCE), profile) == MODULE]
    assert mine
    facts = [adapter.read(SOURCE, path) for path in mine]
    return [hit for one in facts for hit in shortcuts.found_in(one, MODULE, target, layer)]


def test_the_status_commands_module_holds_no_shortcut_line() -> None:
    assert _shortcut_lines() == []
