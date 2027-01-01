"""The REST and MCP entry service lives apart from the wide service module (issue #4775)."""

from __future__ import annotations

import ast
import pathlib

from dev_org.core.observe.quality.quality.history import STORE_NAMES
from dev_org.service.loop import entry_service, service

_SOURCE = pathlib.Path(entry_service.__file__)
_FORBIDDEN = (
    "dev_org.service.loop.service",
    "dev_org.service.loop.loop_control",
    "dev_org.core.delivery.steps.delivery",
    "dev_org.foundation.state.pg",
)
_PACKAGE = _SOURCE.parents[2]
#: The two entries that drive the entry service (issue #4776).
_ENTRIES = tuple(_PACKAGE / "entries" / "api" / entry / "service.py" for entry in ("rest", "mcp"))


def _imported_modules(source: pathlib.Path = _SOURCE) -> list[str]:
    """Every module a source file imports, by its full name, type-only imports too."""
    names: list[str] = []
    for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
            names.extend(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def _reaches(name: str, forbidden: str) -> bool:
    """Whether an imported name is the forbidden module or a part of it."""
    return name == forbidden or name.startswith(f"{forbidden}.")


def test_the_entry_service_does_not_import_the_wide_service() -> None:
    """The entry module never imports dev_org.service.loop.service, the loop, the deliveries or the database."""
    reached = [n for n in _imported_modules() for f in _FORBIDDEN if _reaches(n, f)]
    assert reached == []


def test_rest_and_mcp_take_the_entry_service_from_its_own_module() -> None:
    """Both entries import the entry service and its records from its module, never the wide service."""
    for source in _ENTRIES:
        names = _imported_modules(source)
        assert [n for n in names if _reaches(n, "dev_org.service.loop.service")] == [], source
        taken = {
            "dev_org.service.loop.entry_service.EntryService",
            "dev_org.service.loop.entry_service.EntryRecords",
        }
        assert taken <= set(names), source


def test_the_entry_service_does_not_take_the_whole_store() -> None:
    """The entry module never names the whole record store, so the whole-store measure need not list it."""
    whole = {f"dev_org.{name}" for name in STORE_NAMES}
    assert [
        n for n in _imported_modules() if n in whole or _reaches(n, "dev_org.foundation.state.store")
    ] == []


def test_the_service_still_offers_both_names() -> None:
    """Every old import from dev_org.service.loop.service still finds the same class."""
    assert service.EntryService is entry_service.EntryService
    assert service.EntryRecords is entry_service.EntryRecords
    assert {"EntryService", "EntryRecords"} <= set(service.__all__)
