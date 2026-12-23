"""The REST and MCP entries ask only for the records they call (issue #3298).

Both entries answer callers outside dev-org, so a change to a kind of record
they never read should not reach them. These tests read every file in the two
entry folders and the store each entry service is handed.
"""

from __future__ import annotations

import ast
import inspect
import pathlib

from dev_org.mcp import McpService
from dev_org.rest import RestService
from dev_org.rest.service import RestRecords
from dev_org.service import EntryRecords
from dev_org.state.store import Store

SRC = pathlib.Path(__file__).parent.parent / "src" / "dev_org"


def _store_imports(path: pathlib.Path) -> list[int]:
    """The lines in ``path`` that import or reach dev-org's whole ``Store``."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported = [node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    reached = [node for node in ast.walk(tree) if isinstance(node, ast.Attribute)]
    lines = [node.lineno for node in imported if "Store" in {alias.name for alias in node.names}]
    return lines + [node.lineno for node in reached if node.attr == "Store"]


def test_no_file_in_the_rest_or_mcp_entry_takes_the_whole_store() -> None:
    files = sorted((SRC / "rest").glob("*.py")) + sorted((SRC / "mcp").glob("*.py"))
    found = {str(path.relative_to(SRC)): _store_imports(path) for path in files}
    assert files
    assert {name: lines for name, lines in found.items() if lines} == {}


def test_each_entry_service_is_handed_a_record_contract_not_the_whole_store() -> None:
    rest = inspect.signature(RestService.__init__).parameters["store"].annotation
    mcp = inspect.signature(McpService.__init__).parameters["store"].annotation
    assert (rest, mcp) == ("RestRecords", "EntryRecords")
    assert EntryRecords in RestRecords.__mro__
    assert _methods(RestRecords) < _methods(Store)


def _methods(contract: type) -> set[str]:
    """The public names a record contract asks for."""
    return {name for name in dir(contract) if not name.startswith("_")}
