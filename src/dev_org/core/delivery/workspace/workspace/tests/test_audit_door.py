"""The audit command reaches the core through one door (issue #4040)."""

from __future__ import annotations

import ast
import importlib.util
import pathlib
from datetime import UTC, datetime

import pytest

from dev_org.core.delivery.workspace import workspace
from dev_org.core.observe.watch import audit, audit_door
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board import board
from dev_org.service.hosts import workspace_wiring

SRC = pathlib.Path(__file__).resolve().parents[7] / "src" / "dev_org"
COMMAND = SRC / "entries" / "commands" / "audit" / "board_pass.py"
DOOR = "dev_org.core.observe.watch.audit_door"

# Each name the door hands on unchanged, and the core module it comes from.
ORIGINS = {
    "KINDS": audit,
    "AuditFinding": audit,
    "AuditRepairer": audit,
    "AuditSource": audit,
    "OpenHold": audit,
    "TraceRow": audit,
    "BoardIssue": board,
}

#: Modules of later domains (ADR-DEV-047) the observe-domain door must not import (issue #6438).
LATER_DOMAINS = {
    "dev_org.core.board.issues.work_view",
    "dev_org.core.delivery.workspace.workspace",
    "dev_org.core.board.store.stored_board",
}


def _submodules(node: ast.ImportFrom) -> list[str]:
    """The modules a ``from package import x`` names, wherever the layer folders nest them (ADR-DEV-047)."""
    found = []
    for alias in node.names:
        name = f"{node.module}.{alias.name}"
        try:
            spec = importlib.util.find_spec(name)
        except ModuleNotFoundError:
            spec = None
        if spec is not None:
            found.append(name)
    return found


def _names(node: ast.AST) -> list[str]:
    """The modules one import statement reaches; ``from dev_org.core import x`` reaches ``x``."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if not isinstance(node, ast.ImportFrom) or not node.module:
        return []
    return _submodules(node) or [node.module]


def _modules(path: pathlib.Path) -> set[str]:
    """Every absolute module ``path`` imports, also under TYPE_CHECKING."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        found.update(_names(node))
    return found


def test_the_audit_command_imports_only_the_audit_door() -> None:
    """The command reaches no core module past the audit door."""
    core = {name for name in _modules(COMMAND) if name.startswith("dev_org.core")}
    assert core == {DOOR}


def test_the_audit_door_knows_no_adapter() -> None:
    """The door imports only core modules, its model included, never the gateway or an engine (ADR-DEV-012)."""
    ours = {
        name
        for name in _modules(SRC / "core" / "observe" / "watch" / "audit_door.py")
        if name.startswith("dev_org")
    }
    assert {name for name in ours if not name.startswith(("dev_org.core", "dev_org.model"))} == set()


@pytest.mark.parametrize(("name", "origin"), ORIGINS.items())
def test_the_audit_door_passes_the_core_names_through(name: str, origin: object) -> None:
    assert getattr(audit_door, name) is getattr(origin, name)


def test_the_audit_door_calls_the_core_at_run_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """A replaced core function is obeyed through the door, so patches still reach it."""
    calls: list[str] = []

    def record(name: str, answer: object = None) -> object:
        def call(*_args: object, **_kwargs: object) -> object:
            calls.append(name)
            return answer

        return call

    monkeypatch.setattr(audit, "audit", record("audit", []))
    monkeypatch.setattr(audit, "repair", record("repair", []))
    monkeypatch.setattr(workspace, "delivery_branches", record("branches", ["b"]))
    monkeypatch.setattr(workspace, "discard_branch", record("discard"))
    source = object()
    assert audit_door.audit(source) == []  # type: ignore[arg-type]
    assert audit_door.repair([], source, object()) == []  # type: ignore[arg-type]
    assert workspace_wiring.delivery_branches("o/n") == ["b"]
    workspace_wiring.discard_branch("o/n", "x")
    assert calls == ["audit", "repair", "branches", "discard"]


def test_the_audit_door_imports_no_later_domain() -> None:
    """The door shows what happened; the command hands it the branches and work rows (issue #6438)."""
    assert _modules(SRC / "core" / "observe" / "watch" / "audit_door.py") & LATER_DOMAINS == set()


def test_the_work_rows_are_the_work_views_snapshot() -> None:
    """The wiring's work rows are what the work view reads over an empty trace."""
    assert workspace_wiring.work_rows(InMemoryStore(), datetime.now(UTC)) == []
