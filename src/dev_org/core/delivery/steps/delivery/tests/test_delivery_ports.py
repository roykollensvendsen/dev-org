"""The runner's gateway and engine contracts live in their own file (issue #1755)."""

from __future__ import annotations

import ast
import pathlib

import dev_org.core.delivery.steps.delivery as runner
from dev_org.core.delivery.steps.delivery import ports

PORTS = (
    "DeliveryGateway",
    "PrDraftGateway",
    "PartialReleaseGateway",
    "IssueLabelGateway",
    "PrFinalizeGateway",
    "EngineAdapter",
    "MergedGateway",
    "ReviewGateway",
)

PORTS_FILE = pathlib.Path(ports.__file__)


def test_the_runner_package_reexports_each_port() -> None:
    """AC1: each port is defined in ports.py and is the same object the package exports."""
    for name in PORTS:
        port = getattr(ports, name)
        assert port.__module__ == "dev_org.core.delivery.steps.delivery.ports", name
        assert getattr(runner, name) is port, name
        assert name in runner.__all__, name


def test_the_ports_import_no_runner_code() -> None:
    """AC2: ports.py imports nothing from the rest of dev_org.core.delivery.steps.delivery."""
    tree = ast.parse(PORTS_FILE.read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0, "a relative import reaches into the runner package"
            imported.append(node.module or "")
            imported.extend(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
    runner_code = [name for name in imported if name.startswith("dev_org.core.delivery.steps.delivery")]
    assert not runner_code, runner_code
