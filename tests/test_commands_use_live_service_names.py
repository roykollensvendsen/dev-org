"""Every name a command reads off the service file still lives there (issue #1040).

The loop's stop marker moved from the service file into the loop control
folder, and one command kept calling it through the service file. Only a
restart with deliveries in flight reached that line, so no test saw it fail.
This guard reads each command module and checks every ``service.<name>`` it
uses, so a name that moves out of the service file is caught at once.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from dev_org.service.loop import service

COMMANDS = Path(service.__file__).parents[2] / "entries" / "commands"


def _service_names(source: Path) -> set[str]:
    tree = ast.parse(source.read_text(encoding="utf-8"))
    return {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "service"
    }


@pytest.mark.parametrize("source", sorted(COMMANDS.rglob("*.py")), ids=lambda path: path.name)
def test_every_service_name_a_command_uses_exists(source: Path) -> None:
    missing = sorted(name for name in _service_names(source) if not hasattr(service, name))
    assert missing == [], f"{source.name} reads names the service file no longer has: {missing}"
