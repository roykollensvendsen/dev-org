"""The loop's other machines get their lanes from the wiring (issue #3551)."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.adapters.agents.ssh import NodeLanes
from dev_org.adapters.agents.ssh.node import SshNode
from dev_org.entries.commands.work import node_work, node_work_wiring

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

COMMAND = Path(node_work.__file__)


@dataclass(frozen=True)
class StandInMachine:
    lanes: int


@dataclass
class StandInLanes:
    local: Callable[[Any], object]
    local_lanes: int
    nodes: Sequence[StandInMachine]
    on_event: Callable[[str, dict[str, object]], None]

    @property
    def lanes(self) -> int:
        return self.local_lanes + sum(node.lanes for node in self.nodes)

    def __call__(self, chosen: Any, /) -> object:
        return ("stand-in", self.local(chosen))


def _local(_issue: Any) -> str:
    return "local"


def _no_event(_kind: str, _payload: dict[str, object]) -> None:
    return None


def test_the_command_imports_nothing_from_the_engine_side() -> None:
    tree = ast.parse(COMMAND.read_text(encoding="utf-8"))
    names = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    names += [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    assert not [name for name in names if name.startswith("dev_org.adapters.agents")]


def test_the_command_runs_on_stand_in_lanes_without_ssh() -> None:
    deliver, width = node_work.with_nodes(
        _local,
        local_lanes=2,
        on_event=_no_event,
        nodes=[StandInMachine(lanes=3)],
        build_lanes=StandInLanes,
    )
    assert width == 5
    assert isinstance(deliver, StandInLanes)
    assert deliver("7") == ("stand-in", "local")


def test_without_a_machine_with_lanes_the_loop_keeps_its_own_deliver() -> None:
    deliver, width = node_work.with_nodes(
        _local,
        local_lanes=2,
        on_event=_no_event,
        nodes=[StandInMachine(lanes=0)],
        build_lanes=StandInLanes,
    )
    assert (deliver, width) == (_local, 2)


def test_the_wiring_builds_ssh_lanes_from_the_configured_machines(tmp_path: Path) -> None:
    settings_file = tmp_path / "config.toml"
    settings_file.write_text(
        '[nodes.home]\nkind = "ssh"\nhost = "home"\nlanes = 2\ncheckout = "/srv/dev-org"\n'
        '[nodes.other]\nkind = "local"\nlanes = 4\n'
    )
    deliver, width = node_work_wiring.with_nodes(
        _local, local_lanes=1, on_event=_no_event, settings_file=settings_file
    )
    assert isinstance(deliver, NodeLanes)
    assert deliver.nodes == [SshNode(name="home", host="home", lanes=2, checkout="/srv/dev-org")]
    assert deliver.local is _local
    assert deliver.command == node_work.REMOTE_DELIVERY
    assert width == 3


def test_the_wiring_without_ssh_machines_hands_back_the_loops_deliver(tmp_path: Path) -> None:
    deliver, width = node_work_wiring.with_nodes(
        _local, local_lanes=2, on_event=_no_event, settings_file=tmp_path / "missing.toml"
    )
    assert (deliver, width) == (_local, 2)
