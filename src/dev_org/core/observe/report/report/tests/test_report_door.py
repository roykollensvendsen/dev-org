"""The iteration command reaches the report through one door (issue #3938)."""

from __future__ import annotations

import ast
import pathlib

from dev_org.core.generation.build import iteration_report
from dev_org.core.observe.log import log
from dev_org.core.observe.report import report, report_door
from dev_org.core.observe.report.report import iteration_close
from dev_org.model.contracts.adapter_contracts import board

SRC = pathlib.Path(__file__).resolve().parents[7] / "src" / "dev_org"
COMMAND = SRC / "entries" / "cli" / "iteration.py"
DOOR = "dev_org.core.observe.report.report_door"

# Each name the door offers, and the core module it comes from.
ORIGINS = {
    "SLICE_DONE": iteration_close,
    "SLICE_MOVED_OUT": iteration_close,
    "IterationSources": iteration_close,
    "SliceStatus": iteration_close,
    "build_report": iteration_close,
    "render": report,
    "LogError": log,
    "LogRecord": log,
    "MilestoneBoard": board,
    "build_iteration_report": iteration_report,
    "delivery_outcomes": iteration_report,
}


def _nodes() -> list[ast.AST]:
    return list(ast.walk(ast.parse(COMMAND.read_text(encoding="utf-8"))))


def _modules() -> list[str]:
    """Every absolute module the command imports, also under TYPE_CHECKING."""
    found = [alias.name for node in _nodes() if isinstance(node, ast.Import) for alias in node.names]
    froms = [node for node in _nodes() if isinstance(node, ast.ImportFrom)]
    return found + [node.module for node in froms if node.module]


def _taken_from_the_door() -> set[str]:
    froms = [node for node in _nodes() if isinstance(node, ast.ImportFrom)]
    return {alias.name for node in froms if node.module == DOOR for alias in node.names}


def _moved() -> list[str]:
    """The names whose object in the door is not the core module's own."""
    return [
        name for name, origin in ORIGINS.items() if getattr(report_door, name) is not getattr(origin, name)
    ]


def test_the_iteration_command_imports_only_the_report_door() -> None:
    """The command reaches no core module past the report door."""
    core = [name for name in _modules() if name.startswith("dev_org.core")]
    assert core
    assert set(core) == {DOOR}


def test_the_report_door_passes_the_core_names_through() -> None:
    """The door offers exactly what the command takes, each the core's own object."""
    assert set(report_door.__all__) == set(ORIGINS)
    assert _taken_from_the_door() == set(ORIGINS)
    assert _moved() == []
