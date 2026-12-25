"""The REST and MCP entries reach their shared use cases without the loop (issue #4487).

The entry service once lived in the module that wires the loop, the deliveries
and the database, so both entries reached nearly all of dev-org through it.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org import entry_service, service
from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.quality import measure as quality
from dev_org.mcp import service as mcp_service
from dev_org.rest import service as rest_service

PACKAGE = pathlib.Path(entry_service.__file__).parent


def _imported_modules(path: pathlib.Path) -> set[str]:
    """Every dev_org module a file imports, with ``from dev_org import x`` read as ``dev_org.x``."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        if isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


def _entry_files() -> list[pathlib.Path]:
    """Every Python file of the REST and MCP entries."""
    return sorted([*(PACKAGE / "rest").rglob("*.py"), *(PACKAGE / "mcp").rglob("*.py")])


def test_the_entry_service_does_not_import_the_loop_service() -> None:
    """The shared use cases live in a module of their own that never names the loop's service."""
    assert "dev_org.service" not in _imported_modules(pathlib.Path(entry_service.__file__))
    assert not hasattr(service, "EntryService")
    assert not hasattr(service, "EntryRecords")


def test_rest_and_mcp_take_the_entry_service_from_its_own_module() -> None:
    """Both entries build the entry service from its new home, and none imports the loop's service."""
    assert vars(rest_service)["EntryService"] is entry_service.EntryService
    assert vars(mcp_service)["EntryService"] is entry_service.EntryService
    for path in _entry_files():
        assert "dev_org.service" not in _imported_modules(path), f"{path.name} imports dev_org.service"


def test_rest_and_mcp_reach_far_less_than_the_loop_service() -> None:
    """The coupling measure sees the cut: each entry depends on under half of what the loop's service does.

    While the entries imported the loop's service, each reached at least
    everything it reaches, so this falls back the moment the import returns.
    """
    doc = quality.measure(PACKAGE, adapter=PythonAdapter())
    reach = {row["module"]: row["reach"] for row in doc["modules"]}
    assert reach["rest"] * 2 < reach["service"], reach["rest"]
    assert reach["mcp"] * 2 < reach["service"], reach["mcp"]
