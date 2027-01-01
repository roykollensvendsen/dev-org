"""The status, health and show commands reach no adapter past the core (issue #3949).

Epic #3322 wants every interface to talk to the core through its doors, never
to the engines, GitHub or the machines directly. The quality document counts
such an import as a shortcut; these tests read the imports of the status
folder itself, with the same profile, so a new shortcut fails here first.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.core.observe.quality.quality import shortcuts
from dev_org.core.observe.quality.quality.profile import CLEAN
from dev_org.entries.commands import status

FOLDER = pathlib.Path(str(status.__file__)).parent
#: The package the folder sits in, for resolving its relative imports.
PACKAGE = ("dev_org", "commands", "status")


def _absolute(node: ast.ImportFrom) -> str:
    """The dotted name a ``from`` import reads, with a relative one made absolute."""
    if not node.level:
        return node.module or ""
    base = PACKAGE[: len(PACKAGE) - node.level + 1]
    return ".".join([*base, *([node.module] if node.module else [])])


def _imports(path: pathlib.Path) -> list[str]:
    """Every dotted name one file imports, inside functions and type-only blocks too."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    plain = [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    froms = [_absolute(node) for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    return plain + froms


def _layer(name: str) -> str | None:
    """The quality profile's layer of a dev-org import, or None for one from outside."""
    root, *parts = name.split(".")
    if root != "dev_org" or not parts:
        return None
    return CLEAN.layer_of(".".join(parts[:2]))


def _shortcuts() -> list[str]:
    files = sorted(FOLDER.glob("*.py"))
    assert files, "the status command folder holds no Python file"
    found = [(f, n) for f in files for n in _imports(f)]
    return [f"{f.name}: {n}" for f, n in found if _layer(n) in shortcuts.ADAPTERS]


def test_no_status_module_imports_the_gateway_or_the_agents() -> None:
    names = [n for f in FOLDER.glob("*.py") for n in _imports(f)]
    assert names
    direct = [n for n in names if n.startswith(("dev_org.adapters.gateway", "dev_org.adapters.agents"))]
    assert not direct, "take these through the service: " + ", ".join(direct)


def test_the_status_commands_hold_no_shortcut_into_an_adapter_layer() -> None:
    """The ``shortcuts`` count of ``commands.status`` in the quality document is 0."""
    left = _shortcuts()
    assert not left, "these reach an adapter past the core: " + ", ".join(left)


def test_the_layer_reading_sees_an_adapter_import() -> None:
    """The guard itself can fail: a gateway import lands in an adapter layer."""
    assert _layer("dev_org.adapters.gateway.github") in shortcuts.ADAPTERS
    assert _layer("dev_org.adapters.agents.acp") in shortcuts.ADAPTERS
    assert _layer("dev_org.core.board.issues.status_door") not in shortcuts.ADAPTERS
