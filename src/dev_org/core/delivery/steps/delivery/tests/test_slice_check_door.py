"""The ready and issue checks reach the core through one door (issue #3922, epic #3322)."""

from __future__ import annotations

import ast

from tests import test_architecture as rules
from tests.test_interfaces_import_no_adapter import adapter_imports

from dev_org.core.delivery.steps import delivery
from dev_org.core.plan.slices import slice_check_door
from dev_org.entries.commands import issue_check, ready_check

DOOR = rules.CORE / "plan" / "slices" / "slice_check_door.py"
COMMANDS = ("ready_check.py", "issue_check.py")
#: The doors the two commands may open into the core; nothing else of it.
DOORS = ("dev_org.core.plan.slices.slice_check_door", "dev_org.core.board.issues.status_door")


def _names_from(node: ast.AST) -> list[str]:
    if isinstance(node, ast.ImportFrom) and node.level == 0:
        return [f"{node.module}.{alias.name}" for alias in node.names]
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    return []


def _core_imports(command: str) -> list[str]:
    tree = ast.parse((rules.SRC / "entries" / "commands" / command).read_text())
    names = [name for node in ast.walk(tree) for name in _names_from(node)]
    return sorted(name for name in names if name.startswith("dev_org.core"))


def _outside_the_doors(command: str) -> list[str]:
    return [name for name in _core_imports(command) if not any(name.startswith(door) for door in DOORS)]


def test_the_slice_checks_use_only_their_door() -> None:
    for command in COMMANDS:
        assert _core_imports(command), command
        assert _outside_the_doors(command) == [], command


def test_neither_check_imports_the_delivery_module() -> None:
    for command in COMMANDS:
        assert "dev_org.core.delivery.steps.delivery" not in {
            name.rsplit(".", 1)[0] for name in _core_imports(command)
        }
    assert vars(ready_check)["DeliveryError"] is delivery.DeliveryError
    assert vars(issue_check)["DeliveryError"] is slice_check_door.DeliveryError


def test_the_door_takes_delivery_error_from_its_own_file() -> None:
    tree = ast.parse(DOOR.read_text())
    names = [name for node in ast.walk(tree) for name in _names_from(node)]
    assert [name for name in names if f"{name}.".startswith("dev_org.core.delivery.steps.delivery.")] == []
    assert slice_check_door.DeliveryError is delivery.DeliveryError


def test_the_slice_check_door_knows_no_adapter() -> None:
    assert adapter_imports(DOOR) == []


def test_every_name_the_door_offers_is_there() -> None:
    missing = [name for name in slice_check_door.__all__ if not hasattr(slice_check_door, name)]
    assert missing == []
