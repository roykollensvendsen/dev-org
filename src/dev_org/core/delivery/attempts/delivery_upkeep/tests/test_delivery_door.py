"""The commands reach the delivery area only through its door (issue #3915, epic #3322)."""

from __future__ import annotations

import ast
import pathlib

from dev_org.core.delivery.attempts import delivery_door
from dev_org.core.delivery.attempts.delivery_upkeep import checkout, generators, pytest_sweep, sweep
from dev_org.core.delivery.steps import delivery

COMMANDS = pathlib.Path(__file__).resolve().parents[7] / "src" / "dev_org" / "entries" / "commands"
DELIVERY = "dev_org.core.delivery.steps.delivery"


def _names_reached(node: ast.AST) -> list[str]:
    """The modules one import statement reaches, a ``from core import delivery`` included."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if not isinstance(node, ast.ImportFrom) or not node.module:
        return []
    return [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]


def _reaches_delivery(path: pathlib.Path) -> list[str]:
    """Every name in ``path`` that is the delivery package or one of its submodules."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    reached = [name for node in ast.walk(tree) for name in _names_reached(node)]
    return [name for name in reached if name == DELIVERY or name.startswith(f"{DELIVERY}.")]


def test_no_command_imports_the_delivery_package() -> None:
    """Every file in the commands folder, nested ones too, goes through the door."""
    offenders = {
        str(path.relative_to(COMMANDS)): found
        for path in sorted(COMMANDS.rglob("*.py"))
        if (found := _reaches_delivery(path))
    }
    assert offenders == {}


def test_the_door_offers_the_names_the_commands_use() -> None:
    """The door hands on the delivery area's own objects, so behaviour stays the same."""
    assert delivery_door.DeliveryError is delivery.DeliveryError
    assert delivery_door.default_workspace is checkout.default_workspace
    assert delivery_door.GENERATORS is generators.GENERATORS
    assert delivery_door.sweep_old_pytest_runs is pytest_sweep.sweep_old_pytest_runs
    assert delivery_door.sweep_old_trace_copies is pytest_sweep.sweep_old_trace_copies
    assert delivery_door.PytestSweep is pytest_sweep.PytestSweep
    assert delivery_door.WorkspaceSweep is sweep.WorkspaceSweep
    assert delivery_door.SweepPorts is sweep.SweepPorts
    assert delivery_door.issue_of is sweep.issue_of
    assert delivery_door.TMP_SWEPT_EVENT == sweep.TMP_SWEPT_EVENT


def test_the_door_does_not_import_the_delivery_package() -> None:
    """The door takes only housekeeping, so it never reaches the runner (issue #5306)."""
    assert _reaches_delivery(pathlib.Path(delivery_door.__file__)) == []


def test_the_upkeep_package_imports_nothing_from_delivery() -> None:
    """The housekeeping package stays below the runner, so the runner may import it."""
    upkeep = pathlib.Path(checkout.__file__).parent
    offenders = {
        path.name: found for path in sorted(upkeep.glob("*.py")) if (found := _reaches_delivery(path))
    }
    assert offenders == {}


def test_the_door_offers_nothing_beyond_its_list() -> None:
    """The door's list is exactly the names the commands need, and nothing else."""
    assert sorted(delivery_door.__all__) == sorted(
        [
            "CopyRecorder",
            "DEFAULT_OPEN_PR_LIMIT",
            "DeliveryError",
            "GENERATORS",
            "GraphKeeper",
            "LaneRoom",
            "Limits",
            "LimitsError",
            "MainWatchGateway",
            "MainWatchStep",
            "MergeTimer",
            "Places",
            "PytestSweep",
            "SweepPorts",
            "TMP_SWEPT_EVENT",
            "WorkspaceSweep",
            "comparing",
            "default_workspace",
            "issue_of",
            "journalled_red",
            "lanes_line",
            "loop_handover",
            "parse_open_pr_limit",
            "pick",
            "ready_on_ci_round",
            "restart_handoff",
            "scratch_warning",
            "sweep_old_pytest_runs",
            "sweep_old_trace_copies",
            "waiting_for_main",
        ]
    )
