"""The commands reach the machines through the core's one door (issue #3811).

Epic #3322 asks that an interface reach the core through one small door per
area. Issue #3502 moved the commands onto ``dev_org.model.machines.machines_door``;
these tests hold every command to it, and show the two commands that rent or
reach a machine still answer as they did.
"""

from __future__ import annotations

import argparse
import ast
from pathlib import Path
from typing import Any

import pytest
from tests import test_architecture as rules

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.adapters.agents.ssh import NodeLanes
from dev_org.adapters.machines.providers.tests import test_sandbox_job as sandbox_tests
from dev_org.core.observe.quality.quality import measure
from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.entries.commands import sandbox as sandbox_cmd
from dev_org.entries.commands.work import node_work, node_work_wiring

COMMANDS = rules.SRC / "entries" / "commands"
#: The machines a command may only reach through the door: the rented-room
#: layer, its old name, and the ssh adapters for the loop's other machines.
MACHINES = (
    "dev_org.machines",
    "dev_org.adapters.machines.providers",
    "dev_org.adapters.machines.runtime",
    "dev_org.adapters.agents.ssh",
)
#: The stand-in room the sandbox tests rent, shared rather than copied.
room = sandbox_tests.room
#: A sandbox run on the stand-in provider, as the command line would give it.
_ARGS = argparse.Namespace(
    provider="fake",
    commit=None,
    job_command="pytest -q",
    result="report.xml",
    out=None,
    lifetime=None,
    timeout=None,
)


@pytest.fixture(scope="module")
def modules() -> dict[str, dict[str, Any]]:
    """What ``dev-org quality --json`` says of each module."""
    profile = quality_profile.load(rules.SRC.parents[1])
    doc = measure.measure(rules.SRC, adapter=PythonAdapter(), profile=profile)
    return {m["module"]: m for m in doc["modules"]}


def _imports(path: Path) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return names


def test_no_command_imports_the_machines_adapter(modules: dict[str, dict[str, Any]]) -> None:
    """AC1: no command file imports the machines layer, and the measure finds no shortcut to it."""
    direct = [
        f"{path.name}: {name}"
        for path in sorted(COMMANDS.rglob("*.py"))
        for name in _imports(path)
        if name in MACHINES or name.startswith(tuple(f"{m}." for m in MACHINES))
    ]
    assert direct == []
    layer = {name for name, kind in quality_profile.CLEAN.members.items() if kind == "machines"}
    shortcuts = [
        (name, line["to"])
        for name, module in modules.items()
        if name.startswith("entries.commands.")
        for line in module["shortcut_lines"]
        if line["to"] in layer
    ]
    assert shortcuts == []


def test_the_machine_commands_answer_as_before_through_the_door(
    room: Any,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """AC2: the sandbox refusal and the SSH lanes come out as before, through the door."""
    assert sandbox_cmd.sandbox(_ARGS) == 1
    assert "no room was made and nothing runs locally instead." in capsys.readouterr().out
    assert room.made == []
    settings_file = tmp_path / "config.toml"
    settings_file.write_text('[nodes.home]\nkind = "ssh"\nhost = "home"\nlanes = 2\ncheckout = "/srv"\n')
    deliver, width = node_work_wiring.with_nodes(
        str, local_lanes=1, on_event=lambda _kind, _payload: None, settings_file=settings_file
    )
    assert (isinstance(deliver, NodeLanes), width) == (True, 3)
    assert "dev_org.model.machines.machines_door" in _imports(Path(node_work.__file__))


def test_the_door_adds_no_cycle_and_no_upward_import(modules: dict[str, dict[str, Any]]) -> None:
    """AC3: the door and the commands sit in no cycle, and none imports up the layers."""
    checked = {name: m for name, m in modules.items() if name.startswith("entries.commands.")}
    checked["model.machines.machines_door"] = modules["model.machines.machines_door"]
    assert [name for name, m in checked.items() if m["in_cycle"]] == []
    assert [name for name, m in checked.items() if m["upward_imports"]] == []
