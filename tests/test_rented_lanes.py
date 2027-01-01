"""Lanes on TrajRL deliver as ``dev-org deliver --place trajrl`` does (issue #3084).

The TrajRL program is the fake that command's own tests use. The loop, the
settings, the checks before renting and the delivery entry are the real ones.
"""

from __future__ import annotations

import argparse
import json
import pathlib
from typing import TYPE_CHECKING

import pytest
from tests import test_trajrl_place
from tests.test_board_loop import issue

from dev_org import cli
from dev_org.adapters.machines.runtime.places import Places
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.limits import parse_limits
from dev_org.entries.commands import places as places_view
from dev_org.entries.commands import status as status_view
from dev_org.entries.commands import work
from dev_org.entries.commands.work import engine_lanes_wiring, rented_lanes, rented_places
from dev_org.foundation.state.trace_records import rented_rows
from dev_org.service import settings
from dev_org.service.delivery import delivery_wiring

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.test_trajrl_place import _Rig

rig = test_trajrl_place.rig  # the fixture: a checkout, a journal and the fake TrajRL program
LANES = "[lanes]\nclaude-code = 1\n[lanes.trajrl]\nopencode = 2"


def _ask_lanes(text: str = LANES) -> None:
    path = pathlib.Path.home() / "config.toml"
    path.write_text(f"{path.read_text()}\n{text}\n")


def _drop_setting(name: str) -> None:
    path = pathlib.Path.home() / "config.toml"
    kept = [line for line in path.read_text().splitlines() if not line.startswith(f"{name} =")]
    path.write_text("\n".join(kept))


def _events(rig: _Rig, kind: str) -> list[dict[str, object]]:
    return [dict(row["payload"]) for row in rig.rows if row.get("event_type") == kind]


def _wire(rig: _Rig) -> work._Lanes:
    """The lanes as ``dev-org work`` wires them, their events in the rig's trace."""

    def on_event(kind: str, payload: dict[str, object]) -> None:
        rig.rows.append({"event_type": kind, "payload": payload})

    args = cli.build_parser().parse_args(["work", "--repo", "owner/repo", "--workspace", str(rig.checkout)])
    return vars(work)["_wire_lanes"](args, parse_limits(""), 1, on_event)


def _look(lanes: work._Lanes, *numbers: str) -> None:
    """One look of the real loop at these issues, waiting for what it starts."""
    BoardLoop(
        fetch=lambda: [
            issue(n, labels=("prio:1", "ready"), body=f"## Expected files\n- src/m{n}.py\n") for n in numbers
        ],
        deliver=lanes.deliver,
        on_event=lambda _kind, _payload: None,
        max_concurrent=lanes.at_once,
        engine_lanes=lanes.wired.lanes,
        places=lanes.wired.places(lambda: Places(count=9, short="cores", free="9 cores"), tuple),
    ).run(max_cycles=1, sleep=lambda _s: None, interval_s=0)


def test_a_lane_rents_delivers_and_returns_through_the_place_delivery(rig: _Rig) -> None:
    """AC1: the loop's lane needs the [trajrl] table only, and leaves no machine behind."""
    _ask_lanes("[lanes.trajrl]\nopencode = 2")
    lanes = _wire(rig)
    lanes.wired.rented.hub.has_room = lambda: False  # the hub is full, so the issue goes away from it
    _look(lanes, "349")
    assert (rig.checkout / "made.txt").read_text() == "made in the machine"
    assert (len(rig.delivered), rig.local_engines) == (1, [])
    [made] = rig.rentals()
    [rented], [returned] = _events(rig, "place.rented"), _events(rig, "place.returned")
    assert rented["external_id"] == "GH-349"
    assert rented["machine"] == returned["machine"]
    assert rented["machine"] in made
    assert rig.machines() == []
    [held] = [row for row in rig.journal.rows.values() if row.get("operation") == "spend"]
    assert held["backend"] == "trajrl"


@pytest.mark.parametrize("name", ["usd_per_day", "launch_policies", "passphrase_file", "sign_in_expires_at"])
def test_a_missing_setting_is_named_in_the_trajrl_table(rig: _Rig, name: str) -> None:
    """AC2: the refusal names the setting and its table, and the issue is not picked for the lane."""
    _drop_setting(name)
    _ask_lanes("[lanes.trajrl]\nopencode = 2")
    lanes = _wire(rig)
    lanes.wired.rented.hub.has_room = lambda: False
    _look(lanes, "349")
    [refused] = _events(rig, "place.refused")
    assert name in str(refused["why"])
    assert "[trajrl]" in str(refused["why"])
    assert "[places.trajrl]" not in str(refused["why"])
    assert (rig.rentals(), rig.delivered, rig.local_engines) == ([], [], [])


def test_no_program_is_named_in_the_trajrl_table_too(rig: _Rig) -> None:
    """Without a program the usual path is tried, and the refusal says which setting names another."""
    _drop_setting("program")
    assert "program under [trajrl]" in rented_places.refusal("trajrl", "opencode", delivery_wiring)
    assert rig.rentals() == []


def test_a_refused_place_opens_again_after_a_while(rig: _Rig) -> None:
    """A place refused for a spent cap is not asked at every look, and opens once there is money."""
    now = [0.0]
    told: list[str] = []
    gate = rented_places.PlaceGate(
        "trajrl",
        "opencode",
        delivery_wiring,
        lambda _kind, payload: told.append(str(payload["why"])),
        clock=lambda: now[0],
    )
    rig.journal.spent = test_trajrl_place.Decimal(2)
    assert not gate.may_start()
    rig.journal.spent = test_trajrl_place.Decimal(0)
    assert not gate.may_start()
    assert len(told) == 1
    assert "[trajrl] usd_per_day" in told[0]
    now[0] = rented_places.CLOSED_S
    assert gate.may_start()


def _places_shown(rig: _Rig, monkeypatch: pytest.MonkeyPatch, trace: pathlib.Path) -> list[str]:
    """What ``dev-org places`` prints while GH-349 is the one running delivery."""
    trace.write_text("".join(json.dumps(row, default=str) + "\n" for row in rig.rows))
    monkeypatch.setattr(settings, "CONFIG_DIR", trace.parent)
    overview = argparse.Namespace(blocks={"running": [object()]}, repo="o/r", now=None)
    monkeypatch.setattr(status_view, "read_overview", lambda _blocks: overview)
    running = {"issue": 349, "where": {"node": rig.started[0]["node"]}}
    monkeypatch.setattr(status_view, "entry_document", lambda _entry, _overview: running)
    monkeypatch.setattr(places_view, "hub_spend", lambda _now: places_view.Spend(0.0, None))
    monkeypatch.setattr(places_view, "hub_opencode_line", lambda _now: "")
    shown: list[str] = []
    monkeypatch.setattr(places_view.cli_shell, "result", shown.append)
    assert places_view.places(argparse.Namespace(json=False)) == 0
    return shown


def test_places_shows_the_lanes_asked_for_those_running_and_their_machines(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """AC3: while a lane delivers, the view names its machine; the hub's lanes stay free."""
    _ask_lanes()
    starts: list[dict[str, object]] = []
    vars(rig)["started"] = starts
    seam = "dev_org.service.delivery.delivery_wiring.record_session_start"
    monkeypatch.setattr(seam, lambda start, **_: starts.append(start))
    monkeypatch.setattr("dev_org.service.delivery.delivery_wiring.apply_tmux_view", lambda **_: None)
    seen: list[list[str]] = []
    real = test_trajrl_place.trajrl_place.PaidSandbox.end

    def looked_at_first(sandbox: object, machine: str) -> object:
        seen.append(_places_shown(rig, monkeypatch, tmp_path / "view" / "follow.jsonl"))
        return real(sandbox, machine)

    (tmp_path / "view").mkdir()
    monkeypatch.setattr(test_trajrl_place.trajrl_place.PaidSandbox, "end", looked_at_first)
    lanes = _wire(rig)
    lanes.wired.rented.hub.has_room = lambda: False
    _look(lanes, "349")
    [machine] = [event["machine"] for event in _events(rig, "place.rented")]
    [lines] = seen
    assert "hub  0 of 1 lanes busy" in lines
    assert lines[-2:] == ["trajrl  1 of 2 lanes running, 1 machines", f"  {machine}  1 running"]


def _wired(rig: _Rig) -> engine_lanes_wiring.WiredLanes:
    return _wire(rig).wired


def test_the_hub_keeps_its_memory_rule_beside_the_rented_lanes(rig: _Rig) -> None:
    """Memory for two holds four hub lanes to two, and the rented lanes come on top."""
    _ask_lanes("[lanes]\nclaude-code = 4\n[lanes.trajrl]\nopencode = 2")
    wired = _wired(rig)
    assert wired.places(lambda: Places(count=2, short="memory", free="8 GiB"), tuple)().count == 4
    running: list[str] = []
    for number in range(1, 7):
        lane = wired.lanes.assign(issue(str(number)), running)
        running += [lane] if lane else []
    assert running == ["claude-code", "claude-code", "opencode@trajrl", "opencode@trajrl"]
    away = wired.args_for(argparse.Namespace(), issue("3"))
    assert (away.place, wired.engine_of(issue("3"))) == ("trajrl", "opencode")
    assert not hasattr(wired.args_for(argparse.Namespace(), issue("1")), "place")
    wired.releasing(lambda _issue: None)(issue("3"))
    assert not hasattr(wired.args_for(argparse.Namespace(), issue("3")), "place")


def test_only_rented_lanes_named_keeps_the_hubs_own(rig: _Rig) -> None:
    """Without counts for the hub it keeps its lanes, and an issue pinned to it stays there."""
    _ask_lanes("[lanes.trajrl]\nopencode = 2")
    wired = _wired(rig)
    pinned = issue("1", labels=("prio:1", "engine:claude-code"))
    assert wired.lanes.assign(pinned, []) == engine_lanes_wiring.HUB_LANE
    assert wired.engine_of(pinned) is None
    assert rig.calls() == []


@pytest.mark.parametrize(
    ("asked", "why"),
    [("[lanes.trajrl]\nclaude-code = 2", "owner's login"), ("[lanes.moon]\nopencode = 1", "no such place")],
)
def test_a_lane_that_cannot_be_rented_is_refused_by_name(rig: _Rig, asked: str, why: str) -> None:
    _ask_lanes(f"[lanes]\nopencode = 1\n{asked}")
    assert _wired(rig).rented is None
    [refused] = _events(rig, "place.refused")
    assert why in str(refused["why"])


def _rent_and_die(rig: _Rig, machine: str) -> list[dict[str, object]]:
    """A machine that runs, and the row its process left."""
    (rig.folder / "rooms" / machine).mkdir(parents=True)
    return [json.loads(json.dumps(rented_rows.rented_row("trajrl", machine, "GH-1")))]


def _give_back(events: list[dict[str, object]], alive: Callable[[int], bool]) -> list[str]:
    told: list[str] = []
    rented_lanes.give_back_left(events, lambda kind, _payload: told.append(kind), alive)
    return told


def test_a_dead_process_leaves_no_machine_billed(rig: _Rig) -> None:
    """The next loop ends a dead process's machine, and leaves a living one's alone."""
    left = _rent_and_die(rig, "dev-org-1")
    assert _give_back(left, lambda _pid: True) == []
    assert len(rig.machines()) == 1
    assert _give_back(left, lambda _pid: False) == ["place.returned"]
    assert rig.machines() == []


def test_a_machine_that_does_not_end_stays_listed(rig: _Rig) -> None:
    """A machine still billed is never written as returned, whether it is stuck or cannot be asked."""
    left = _rent_and_die(rig, "dev-org-1")
    (rig.folder / "stuck").touch()
    assert _give_back(left, lambda _pid: False) == ["place.return_failed"]
    _drop_setting("program")
    assert _give_back(left, lambda _pid: False) == ["place.return_failed"]
    assert list(rented_rows.open_machines(left, "trajrl")) == ["dev-org-1"]
