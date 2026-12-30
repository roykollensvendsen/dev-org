"""The commands issue #3848 names reach the machines only through the core (issue #3848).

Issue #3502 gave the commands one door, ``dev_org.core.machines_door``.
Issue #3848 named the place, upkeep and shell modules as the ones to move.
These tests pin those three to the door, and the door to the core alone.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest
from tests import test_architecture as rules

from dev_org.agents.quality_python import PythonAdapter
from dev_org.core import machines_door
from dev_org.core.quality import measure
from dev_org.core.quality import profile as quality_profile

#: The modules issue #3848 names, as the quality document calls them.
NAMED = ("commands.places", "commands.upkeep", "cli_shell")
#: The machines layer under every name it has had.
MACHINES = ("dev_org.machines", "dev_org.providers", "dev_org.runtime")


def _imports(path: Path) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return names


def _file(module: str) -> Path:
    return rules.SRC / (module.replace(".", "/") + ".py")


@pytest.fixture(scope="module")
def modules() -> dict[str, dict[str, Any]]:
    """What ``dev-org quality --json`` says of each module."""
    profile = quality_profile.load(rules.SRC.parents[1])
    doc = measure.measure(rules.SRC, adapter=PythonAdapter(), profile=profile)
    return {m["module"]: m for m in doc["modules"]}


def test_the_named_commands_import_no_machines_module() -> None:
    """AC1: the place, upkeep and shell modules import nothing from the machines layer."""
    found = [(m, n) for m in NAMED for n in _imports(_file(m)) if n.startswith(MACHINES)]
    assert found == []


def test_the_door_depends_only_on_the_core() -> None:
    """AC2: the door imports only the standard library and the core itself."""
    outside = [
        n
        for n in _imports(Path(machines_door.__file__))
        if n.startswith("dev_org") and not n.startswith("dev_org.core")
    ]
    assert outside == []


def test_the_named_commands_hold_no_shortcut_and_no_upward_import(modules: dict[str, dict[str, Any]]) -> None:
    """AC3: the quality measure counts no shortcut and no upward import in the named modules."""
    counts = {m: (modules[m]["shortcuts"], modules[m]["upward_imports"]) for m in NAMED}
    assert counts == dict.fromkeys(NAMED, (0, 0))
