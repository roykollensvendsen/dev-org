"""The REST and MCP entry service lives apart from the wide service module (issue #4775)."""

from __future__ import annotations

import ast
import pathlib

from dev_org import entry_service, service

_SOURCE = pathlib.Path(entry_service.__file__)
_FORBIDDEN = ("dev_org.service", "dev_org.loop_control", "dev_org.core.delivery", "dev_org.state.pg")


def _imported_modules() -> list[str]:
    """Every module the entry service's source imports, by its full name."""
    names: list[str] = []
    for node in ast.walk(ast.parse(_SOURCE.read_text(encoding="utf-8"))):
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
    """The entry module never imports dev_org.service, the loop, the deliveries or the database."""
    reached = [n for n in _imported_modules() for f in _FORBIDDEN if _reaches(n, f)]
    assert reached == []


def test_the_service_still_offers_both_names() -> None:
    """Every old import from dev_org.service still finds the same class."""
    assert service.EntryService is entry_service.EntryService
    assert service.EntryRecords is entry_service.EntryRecords
    assert {"EntryService", "EntryRecords"} <= set(service.__all__)
