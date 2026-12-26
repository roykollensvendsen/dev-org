"""The service keeps none of the start and guard steps of a delivery (issue #4846)."""

from __future__ import annotations

import ast
import pathlib

from dev_org import delivery_wiring, service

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
    delivery = [node for node in imports if (node.module or "").startswith("dev_org.core.delivery")]
    return [alias.name for node in delivery for alias in node.names]


#: The engine run reads these off the service, its seams, at call time
#: (issue #4897); the service hands on the wiring's own steps, never a copy.
SEAMED = ("refuse_delivery", "refused_exit", "delivery_clone_remote", "last_check_time")


def test_the_seven_steps_live_in_the_wiring_and_not_in_the_service() -> None:
    for name in MOVED:
        assert callable(getattr(delivery_wiring, name))
        assert not hasattr(service, f"_{name}")
    for name in set(MOVED) - set(SEAMED):
        assert not hasattr(service, name)


def test_the_service_hands_on_the_wiring_steps_the_run_reads() -> None:
    for name in SEAMED:
        assert getattr(service, name) is getattr(delivery_wiring, name)


def test_the_service_imports_ten_delivery_names() -> None:
    assert len(_delivery_names_in_service()) == 10
