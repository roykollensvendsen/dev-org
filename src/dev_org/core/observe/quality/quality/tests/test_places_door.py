"""The places command reaches the rented machines only through the core's door (issue #4274).

Before, the places command imported the rented-place adapter and its machines
reader directly, past the core (epic #3322). The core now offers one door,
``dev_org.core.run.machines.places_door``, and ``dev_org.service.hosts.machines_choice`` picks the adapter
that fulfils it (ADR-DEV-012). These tests pin the command to the door, the
door to the core alone, and the places output to the same lines as before.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.core.run.machines import places_door
from dev_org.entries.commands import places as places_cmd
from dev_org.service.delivery import engine_facts
from dev_org.service.hosts.machines_choice import rented_machines

if TYPE_CHECKING:
    import pytest

#: The machine-adapter modules the places command used to import directly.
REMOVED_ADAPTERS = (
    "dev_org.service.delivery.attempts.trajrl_machines",
    "dev_org.foundation.state.trace_records.rented_rows",
    "dev_org.service.delivery.attempts.trajrl_place",
)
#: The machines layer under every name it has had.
MACHINES = ("dev_org.machines", "dev_org.adapters.machines.providers", "dev_org.adapters.machines.runtime")

#: A delivery on the rented place, whose machine's row names its issue.
RENTED_ROW: dict[str, object] = {
    "event_type": "place.rented",
    "payload": {"place": "trajrl", "machine": "dev-org-1", "external_id": "GH-13"},
}


def _imports(path: Path) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return names


def test_the_places_command_imports_no_machine_adapter() -> None:
    """AC1: the command reaches the machines only through the door and the composition choice."""
    names = _imports(Path(places_cmd.__file__))
    direct = [
        name
        for name in names
        if name.startswith(MACHINES)
        or name in REMOVED_ADAPTERS
        or name.startswith(tuple(f"{m}." for m in REMOVED_ADAPTERS))
    ]
    assert direct == []
    source = Path(places_cmd.__file__).read_text(encoding="utf-8")
    assert "core.run.machines.places_door" in source
    assert "machines_choice" in source


def test_the_door_depends_only_on_the_core() -> None:
    """The door holds only the contract, with no adapter behind it."""
    outside = [
        name
        for name in _imports(Path(places_door.__file__))
        if name.startswith("dev_org") and not name.startswith("dev_org.core")
    ]
    assert outside == []
    assert quality_profile.CLEAN.layer_of("core.run.machines.places_door") == "core"


def test_the_composition_picks_the_adapter_behind_the_door() -> None:
    """The choice names the rented place and reads its machines from the trace."""
    adapter = rented_machines()
    assert adapter.name == "trajrl"
    assert list(adapter.open_machines([RENTED_ROW], "trajrl")) == ["dev-org-1"]


def test_the_places_command_reads_a_rented_place_through_the_door(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The command's real flow reads a rented place's machines through the door (AC2)."""
    monkeypatch.setattr(engine_facts, "place_lane_counts", lambda _lanes: {"trajrl": {"opencode": 2}})
    places = [places_cmd.Place(name="trajrl", issues=[13])]
    rented = places_cmd.read_rented(places, [RENTED_ROW])
    assert places_cmd.rented_lines(rented) == [
        "trajrl  1 of 2 lanes running, 1 machines",
        "  dev-org-1  1 running",
    ]


def test_where_of_keeps_the_rented_place_name() -> None:
    """The rented place's own name stays the door's name, so a bare one is not mis-placed."""
    assert places_cmd.where_of("trajrl") == "trajrl"
    assert places_cmd.where_of("targon›tdx-1") == "targon›tdx-1"
    assert places_cmd.where_of("tdx-1") == "remote›tdx-1"
