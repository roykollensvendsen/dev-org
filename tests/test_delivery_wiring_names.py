"""The service keeps none of the start and guard steps of a delivery (issue #4846)."""

from __future__ import annotations

import ast
import pathlib

from dev_org.service.delivery import delivery_wiring
from dev_org.service.loop import service

MOVED = (
    "loop_startup_cleanup",
    "loop_disk_pause_reason",
    "refuse_delivery",
    "refused_exit",
    "within_deliver_mandate",
    "delivery_clone_remote",
    "last_check_time",
)


def _delivery_names_in_service() -> list[str]:
    tree = ast.parse(pathlib.Path(service.__file__).read_text(encoding="utf-8"))
    imports = [node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    delivery = [
        node for node in imports if f"{node.module}.".startswith("dev_org.core.delivery.steps.delivery.")
    ]
    return [alias.name for node in delivery for alias in node.names]


def test_the_seven_steps_live_in_the_wiring_and_not_in_the_service() -> None:
    for name in MOVED:
        assert callable(getattr(delivery_wiring, name))
        assert not hasattr(service, name)
        assert not hasattr(service, f"_{name}")


def test_the_service_imports_no_name_from_the_delivery_runner() -> None:
    # Issue #4869: the run's seams moved to the delivery wiring.
    assert _delivery_names_in_service() == []
