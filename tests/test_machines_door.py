"""The commands ask the core's door about machines, never the machines layer (issue #3502)."""

from __future__ import annotations

import ast
import shutil
from pathlib import Path
from typing import Any

import pytest
from tests import test_architecture as rules

from dev_org import machines_choice
from dev_org.agents.quality_python import PythonAdapter
from dev_org.agents.ssh.ssh_lanes import NodeLanes
from dev_org.commands import node_work, node_work_wiring
from dev_org.core import machines_door
from dev_org.core.quality import measure
from dev_org.core.quality import profile as quality_profile
from dev_org.providers import spend

#: The packages the quality profile files under the machines layer.
MACHINES = {name for name, layer in quality_profile.CLEAN.members.items() if layer == "machines"}


def test_no_command_imports_the_machines_layer() -> None:
    """AC1: the measure finds no command shortcut into the runtime or the providers."""
    assert {"providers", "runtime"} == MACHINES
    doc = measure.measure(rules.SRC, adapter=PythonAdapter())
    commands = [m for m in doc["modules"] if m["module"].startswith("commands.")]
    assert commands
    assert not [s for m in commands for s in m["shortcut_lines"] if s["to"] in MACHINES]


def test_the_core_door_imports_no_adapter_and_the_choice_sits_in_the_service_layer(tmp_path: Path) -> None:
    """AC2: the door names no adapter, even for a type; the service layer picks the adapters."""
    shutil.copy(rules.CORE / "machines_door.py", tmp_path)
    assert rules.forbidden_imports(tmp_path, (*rules.MACHINES, *rules.ENGINES_AND_BOARDS)) == []
    assert quality_profile.CLEAN.layer_of("core.machines_door") == "core-common"
    assert quality_profile.CLEAN.layer_of("machines_choice") == "service"


def test_the_architecture_rule_catches_a_command_that_imports_the_machines_again(tmp_path: Path) -> None:
    """AC3: the rule tests/test_architecture.py holds the commands to names a new direct import."""
    (tmp_path / "late.py").write_text("from dev_org.runtime.capacity import machine_places\n")
    (tmp_path / "old.py").write_text("import dev_org.machines\n")
    (tmp_path / "ok.py").write_text("from dev_org.core.machines_door import JobRequest\n")
    assert rules.forbidden_imports(tmp_path, rules.FORBIDDEN_IMPORTS["commands"]) == [
        "late.py: imports dev_org.runtime.capacity.machine_places",
        "old.py: imports dev_org.machines",
    ]


def test_the_machine_adds_back_the_room_of_a_draining_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: the chosen machine counts this loop's deliveries and a draining loop's together."""
    counted: list[int] = []
    monkeypatch.setattr(
        machines_choice,
        "machine_places",
        lambda _folder, _limits, in_flight: lambda: counted.append(in_flight()),
    )
    machine = machines_choice.loop_machine()
    machine.places(tmp_path, None, lambda: 2, lambda: ["draining"])()
    machine.places(tmp_path)()
    assert counted == [3, 0]


def test_the_rooms_refuse_what_is_no_room_adapter(tmp_path: Path) -> None:
    """AC2: the core hands the room on unread, so the chosen adapter checks it before any spending."""
    request = machines_door.JobRequest(
        backend="fake",
        rate_usd_per_hour=None,
        repo=tmp_path,
        commit="c",
        argv=[],
        results=[],
        results_dir=None,
        key="k",
        image="i",
        size="s",
        lifetime_s=1,
        timeout_s=1,
    )
    with pytest.raises(TypeError, match="not a rented-room adapter"):
        machines_choice.rented_rooms().run_job(request, sandbox=object(), journal=None)


def test_the_providers_raise_the_refusal_the_core_names() -> None:
    """AC2: a command that catches the door's refusal catches the spend guard's."""
    assert spend.SpendRefused is machines_door.SpendRefused


#: The two engine-side imports node work held before it used the door (issue #3532).
OLD_NODE_IMPORTS = (
    "from dev_org.agents.ssh.ssh_lanes import NodeLanes\nfrom dev_org.agents.ssh.ssh_node import ssh_nodes\n"
)


def _imported(module: Any) -> set[str]:
    """The modules a source file imports from, at any depth, type checking included."""
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    return {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}


def test_node_work_gets_its_ssh_lanes_through_the_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #3532 AC1: no engine-side import is left, and the door's choice supplies machines and lanes."""
    imported = _imported(node_work) | _imported(node_work_wiring)
    assert not [name for name in imported if name.startswith("dev_org.agents")]
    assert "dev_org.core.machines_door" in _imported(node_work)
    assert "dev_org.machines_choice" in _imported(node_work_wiring)
    asked: list[str] = []

    def lanes_running(command: str) -> Any:
        asked.append(command)
        return machines_choice.lanes_running(command)

    monkeypatch.setattr(node_work_wiring, "lanes_running", lanes_running)
    settings_file = tmp_path / "config.toml"
    settings_file.write_text('[nodes.home]\nkind = "ssh"\nhost = "home"\nlanes = 2\ncheckout = "/srv"\n')
    deliver, width = node_work_wiring.with_nodes(
        str, local_lanes=1, on_event=lambda _kind, _payload: None, settings_file=settings_file
    )
    assert isinstance(deliver, NodeLanes)
    assert (width, asked) == (3, [node_work.REMOTE_DELIVERY])


def _shortcuts(src: Path) -> tuple[int, list[str]]:
    """The system's shortcut count, and the names node work reaches by one."""
    doc = measure.measure(src, adapter=PythonAdapter())
    node = [m for m in doc["modules"] if m["module"].startswith("commands.node_work")]
    assert node
    return doc["system"]["shortcuts"], [line["name"] for m in node for line in m["shortcut_lines"]]


def test_node_work_adds_no_shortcut_and_its_old_imports_would_add_two(tmp_path: Path) -> None:
    """Issue #3532 AC2: node work has no shortcut line, and the count is two below its old one."""
    count, names = _shortcuts(rules.SRC)
    assert names == []
    before = tmp_path / "dev_org"
    shutil.copytree(rules.SRC, before, ignore=shutil.ignore_patterns("__pycache__"))
    with (before / "commands" / "node_work.py").open("a", encoding="utf-8") as command:
        command.write(OLD_NODE_IMPORTS)
    old_count, old_names = _shortcuts(before)
    assert old_names == ["agents.ssh.ssh_lanes.NodeLanes", "agents.ssh.ssh_node.ssh_nodes"]
    assert old_count - count == 2
