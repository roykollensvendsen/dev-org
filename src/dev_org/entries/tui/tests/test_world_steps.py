"""The demo's made-up world stays the same, to the last dice throw (issue #2659).

The expected values were recorded from the two long functions that built the
world and played out a place going down, before they were split into steps.
Each part of the world is pinned by a short fingerprint of everything in it,
so a failure names the part that changed. The dice are a part too: a step
that throws them in another order is caught even when the screens look alike.
"""

from __future__ import annotations

import ast
import hashlib
import pathlib
from dataclasses import is_dataclass

import pytest
from rich.text import Text

from dev_org.entries.tui import world as world_module
from dev_org.entries.tui.tests.complexity_door import complexity
from dev_org.entries.tui.world import World

#: Every part of a new world with the seed the recorded screens use, by its fingerprint.
NEW_WORLD: dict[str, str] = {
    "rng": "8c68571e7364",
    "clock": "c63f721015cf",
    "places": "0c7256ba772f",
    "machines": "82a3ad12b779",
    "hubs": "c1416830a399",
    "issues": "895d7c95f5da",
    "idle": "96601a66f0fd",
    "sessions": "3e373ebc6c85",
    "moves": "4f53cda18c2b",
    "events": "541a54f008f1",
    "needs": "9ce97f81c217",
    "banner": "05045f1a8702",
}

#: For each place that goes down: the parts of the world it changes, by their new fingerprints.
AFTER_DOWN: dict[str, dict[str, str]] = {
    "cloud": {
        "machines": "71e962c87259",
        "hubs": "bf2db8f07a34",
        "events": "91f9987c61bc",
        "banner": "c65b5b7a4e42",
    },
    "trajrl": {
        "machines": "4069af489d22",
        "hubs": "0af21b537a93",
        "sessions": "883f01a3b577",
        "moves": "ba36114f357e",
        "events": "dac67c62aba6",
        "banner": "4865f0d43b06",
    },
    "cathedral": {"machines": "b80ffcb12302", "events": "f0977cb622d9", "banner": "a492f0699fe1"},
    "laptop": {"machines": "ec2b76ff19e8", "events": "277770fd6f42", "banner": "e211532049f0"},
}


def _plain(value: object) -> object:
    """A value as plain lists and strings that hold everything it holds, attributes added later included."""
    if isinstance(value, Text):
        return [value.plain, str(value.style), [str(span) for span in value.spans]]
    if is_dataclass(value):
        return [type(value).__name__, _plain(vars(value))]
    if isinstance(value, dict):
        return [[key, _plain(item)] for key, item in value.items()]
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return repr(value)


def _fingerprints(world: World) -> dict[str, str]:
    """Each part of the world by its name, with the dice's next throws as one of the parts."""
    parts = {**vars(world), "rng": world.rng.getstate()}
    return {
        name: hashlib.sha256(repr(_plain(part)).encode()).hexdigest()[:12] for name, part in parts.items()
    }


def _changed(before: dict[str, str], after: dict[str, str]) -> dict[str, str]:
    return {name: mark for name, mark in after.items() if before.get(name) != mark}


def _homes(world: World) -> dict[str, str]:
    """The machine each hub runs on."""
    return {hub.project: f"{hub.place}›{hub.machine}" for hub in world.hubs}


def test_a_new_world_holds_the_same_data() -> None:
    """Every part of a new world, the order of its parts' items and the dice are as recorded."""
    world = World()
    assert (world.now(), len(world.machines), len(world.issues)) == ("14:32", 54, 82)
    assert _fingerprints(world) == NEW_WORLD
    assert _fingerprints(World(seed=12)) != NEW_WORLD, "another seed gives another world"


@pytest.mark.parametrize("place", AFTER_DOWN)
def test_a_place_going_down_changes_the_same_parts(place: str) -> None:
    """From the recorded new world, only the recorded parts change, each to what was recorded."""
    world = World()
    before = _fingerprints(world)
    assert before == NEW_WORLD
    world.place_down(place)
    assert _changed(before, _fingerprints(world)) == AFTER_DOWN[place]


def test_a_place_with_hubs_and_sessions_hands_its_work_on() -> None:
    """The hub resumes on the first machine that may hold it; the sessions move to another place."""
    world = World()
    world.place_down("trajrl")
    assert {m.state for m in world.machines if m.place == "trajrl"} == {"down"}
    assert _homes(world)["docs"] == "cloud›srv-1"
    assert world.banner is not None
    opening, hub, session, *others = world.banner.split("\n")
    assert opening == ("trajrl stopped answering at 14:32. Its lease ran out and the parent moved its work:")
    assert hub == "  ✓ hub docs resumed on cloud›srv-1 from the log copy; no event lost"
    assert session == "  ✓ session shop#404 resumed from its checkpoint (turn 4); 11 turns to redo"
    assert (len(others), len(world.moves)) == (12, 12), "one session finds no free machine and stays"


def test_a_place_where_nothing_runs_says_so() -> None:
    """With nothing to move, the banner is one sentence and no hub changes its machine."""
    world = World()
    homes = _homes(world)
    world.place_down("laptop")
    assert world.banner == "laptop stopped answering at 14:32. Nothing ran there."
    assert (_homes(world), world.moves) == (homes, [])


def test_hubs_stay_when_no_machine_can_take_them() -> None:
    """With the only other place for hubs already down, the hubs keep their machines."""
    world = World()
    world.place_down("trajrl")
    homes = _homes(world)
    world.place_down("cloud")
    assert _homes(world) == homes
    assert world.banner == "cloud stopped answering at 14:32. Nothing ran there."


def test_no_function_of_the_made_up_world_is_over_ten() -> None:
    """Building the world and playing it out count at most 10 a step, as the quality ratchet counts."""
    tree = ast.parse(pathlib.Path(world_module.__file__).read_text(encoding="utf-8"))
    found = {node.name: complexity(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert {"__init__", "place_down"} <= found.keys()
    assert {name: score for name, score in found.items() if score > 10} == {}
