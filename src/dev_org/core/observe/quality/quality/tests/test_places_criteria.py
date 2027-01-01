"""Pins the three acceptance criteria of issue #4274 on the branch's real code.

The change routes the places command's machine reads through a core door, so
the command imports no machine adapter and the shortcuts count of the commands
falls. The criteria here name one test each, against the command's real source
and its real rented-place flow, so a regression past the door fails a named
criterion rather than a whole file.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.core.run.machines import places_door
from dev_org.entries.commands import places as places_cmd
from dev_org.service.delivery import engine_facts
from dev_org.service.hosts.machines_choice import rented_machines

if TYPE_CHECKING:
    import pytest

#: The machine-adapter modules the command used to import directly (epic #3322).
#: The machine rows moved from the attempts package to the trace readers (issue #6439).
REMOVED_ADAPTERS = (
    "dev_org.service.delivery.attempts.trajrl_machines",
    "dev_org.foundation.state.trace_records.rented_rows",
    "dev_org.service.delivery.attempts.trajrl_place",
)
#: The machines layer under every name it has had.
MACHINES = ("dev_org.machines", "dev_org.adapters.machines.providers", "dev_org.adapters.machines.runtime")
#: The repository root, for the quality profile the commands are measured under.
ROOT = Path(__file__).resolve().parents[7]
#: The source tree, as ``dev-org quality --json`` measures it.
SRC = ROOT / "src" / "dev_org"


def _places_shortcuts() -> list[dict[str, object]]:
    """The places command's shortcut lines, as the quality document counts them."""
    doc = quality.measure(SRC, adapter=PythonAdapter(), profile=quality_profile.load(ROOT))
    for module in doc["modules"]:
        if module["module"] == "entries.commands.places":
            return module.get("shortcut_lines") or []
    msg = "the quality document has no commands.places module"
    raise AssertionError(msg)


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


def test_c1_the_command_imports_no_machine_adapter() -> None:
    """AC1: the command reaches machines only through the core door and the choice."""
    direct = [
        name
        for name in _imports(Path(places_cmd.__file__))
        if name.startswith(MACHINES)
        or name in REMOVED_ADAPTERS
        or name.startswith(tuple(f"{m}." for m in REMOVED_ADAPTERS))
    ]
    assert direct == []
    source = Path(places_cmd.__file__).read_text(encoding="utf-8")
    assert "core.run.machines.places_door" in source  # the front door the command asks
    assert "machines_choice" in source  # the composition that picks the adapter


def test_c2_the_two_shortcut_imports_are_gone() -> None:
    """AC2: the command's machine-adapter shortcuts fell from two to none."""
    text = Path(places_cmd.__file__).read_text(encoding="utf-8")
    removed = [module for module in REMOVED_ADAPTERS if module in text]
    assert removed == [], f"the removed machine adapter import {removed} came back"
    # The command still reads a rented place through the door, so the reads
    # the adapters used to answer are answered, just not imported.
    assert places_cmd.RENTED.name == rented_machines().name == "trajrl"
    assert list(places_cmd.RENTED.open_machines([RENTED_ROW], "trajrl")) == ["dev-org-1"]


def test_c2_the_quality_count_of_the_places_shortcuts_is_zero() -> None:
    """AC2: the quality document counts no shortcut from the places command now."""
    lines = _places_shortcuts()
    assert lines == [], f"the quality document still counts a places shortcut: {lines}"


def test_c3_the_places_lines_are_the_same_through_the_door(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC3: the command prints the same rented lines as before, through the door."""
    monkeypatch.setattr(engine_facts, "place_lane_counts", lambda _lanes: {"trajrl": {"opencode": 2}})
    places = [places_cmd.Place(name="trajrl", issues=[13])]
    rented = places_cmd.read_rented(places, [RENTED_ROW])
    assert places_cmd.rented_lines(rented) == [
        "trajrl  1 of 2 lanes running, 1 machines",
        "  dev-org-1  1 running",
    ]
    assert places_cmd.where_of("trajrl") == "trajrl"


def test_the_door_holds_only_the_contract() -> None:
    """The door names the contract in the core, with no adapter behind it."""
    outside = [
        name
        for name in _imports(Path(places_door.__file__))
        if name.startswith("dev_org") and not name.startswith("dev_org.core")
    ]
    assert outside == []
