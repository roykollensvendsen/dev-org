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


def _command_files(commands: Path) -> list[Path]:
    """The command code under ``commands``; a command's own tests folder is left out."""
    return sorted(path for path in commands.rglob("*.py") if "tests" not in path.relative_to(commands).parts)


def _service_names(source: Path) -> set[str]:
    tree = ast.parse(source.read_text(encoding="utf-8"))
    return {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "service"
    }


@pytest.mark.parametrize("source", _command_files(COMMANDS), ids=lambda path: path.name)
def test_every_service_name_a_command_uses_exists(source: Path) -> None:
    missing = sorted(name for name in _service_names(source) if not hasattr(service, name))
    assert missing == [], f"{source.name} reads names the service file no longer has: {missing}"


def test_a_test_moved_beside_a_command_adds_no_case_to_the_suite(tmp_path: Path) -> None:
    """Moving a test into a command's folder keeps the suite's test count (issue #6699)."""
    command = tmp_path / "status" / "render.py"
    moved = tmp_path / "status" / "tests" / "test_render.py"
    moved.parent.mkdir(parents=True)
    command.touch()
    before = _command_files(tmp_path)
    moved.touch()
    assert _command_files(tmp_path) == before == [command]
