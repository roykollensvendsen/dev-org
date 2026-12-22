"""Lanes on a rented place, spread over the machines it rents (issue #2575).

The machines are fakes that say how much room they have, and the money is
the place's own cap counted in memory, so nothing here rents anything. The
loop, the settings and the delivery's engine are the real ones.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import threading
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from tests.test_board_loop import issue

from dev_org import settings
from dev_org.agents.leased_room import LeasedRoom
from dev_org.commands import engine_lanes_wiring, rented_lanes, rented_places
from dev_org.commands import places as places_view
from dev_org.commands import status as status_view
from dev_org.core.board_loop import BoardLoop
from dev_org.providers.sandbox_io import ExecResult, FakeSandbox
from dev_org.providers.spend import CAP_SETTING, GO_SWITCH, Reservation, SpendRefused
from dev_org.runtime import capacity, rented_pool
from dev_org.runtime.places import Places
from dev_org.state.models import Attempt, Task
from dev_org.tui import command

if TYPE_CHECKING:
    from pathlib import Path

GIB_KB = 1024**2
#: A machine with room for three deliveries of 4 GiB memory, one core and 3 GiB disk.
HOLDS_THREE = f"8\nMemAvailable: {13 * GIB_KB} kB\n/dev/vda 1 1 {100 * GIB_KB} 1% /\n"
PLACE = '[places.trajrl]\nusd_per_hour = 1.0\nusd_per_day = {cap}\nlifetime_hours = 1\ncommand = ["engine"]\n'


class Cap:
    """The place's daily cap, counted in memory: a dollar for each machine rented."""

    def __init__(self, cap_usd: int) -> None:
        self.left = cap_usd
        self.settled: list[str] = []

    def reserve(self, place: rented_places.PlaceMoney, key: str) -> Reservation:
        if self.left < 1:
            msg = "today's cap is reserved"
            raise SpendRefused(msg)
        self.left -= 1
        return Reservation(key=key, backend=place.place, day="2026-12-21", reserved_usd=Decimal(1))

    def settle(self, _place: rented_places.PlaceMoney, reservation: Reservation, _cost: object) -> None:
        self.settled.append(reservation.key)


class Rig:
    """The wired lanes on fake machines, with a clock the test moves."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lanes: str, cap: int = 100) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []
        self.now = 0.0
        self.cap = Cap(cap)
        self.answer = HOLDS_THREE

        def run_now(files: dict[str, bytes], argv: object, stdin: bytes) -> ExecResult:
            return self.run(files, argv, stdin)  # looked up on each call, so a test can swap it

        self.sandbox = FakeSandbox(run=run_now)
        self.trace = tmp_path / "follow.jsonl"
        config = tmp_path / "config.toml"
        config.write_text(lanes + "\n" + PLACE.format(cap=cap))
        monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", config)
        monkeypatch.setitem(rented_places.OPENERS, "trajrl", lambda _table: self.sandbox)

        def reserve(place: rented_places.PlaceMoney, key: str) -> Reservation:
            return self.cap.reserve(place, key)

        def settle(place: rented_places.PlaceMoney, held: Reservation, cost: object) -> None:
            self.cap.settle(place, held, cost)

        monkeypatch.setattr(rented_places.PlaceMoney, "reserve", reserve)
        monkeypatch.setattr(rented_places.PlaceMoney, "settle", settle)
        real = rented_pool.RentedPool
        monkeypatch.setattr(
            rented_lanes,
            "RentedPool",
            lambda **ports: real(**ports, clock=lambda: self.now, beside=lambda step: step()),
        )
        self.wired = engine_lanes_wiring.from_settings(self._on_event, self.trace, at_once=2)

    def run(self, _files: dict[str, bytes], argv: object, _stdin: bytes) -> ExecResult:
        out = self.answer if tuple(argv) == capacity.MEASURE_ARGV else ""
        return ExecResult(exit_code=0, timed_out=False, output_tail=out)

    def _on_event(self, kind: str, payload: dict[str, object]) -> None:
        self.events.append((kind, payload))
        with self.trace.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"event_type": kind, "payload": payload}) + "\n")

    def named(self, kind: str) -> list[dict[str, object]]:
        return [payload for name, payload in self.events if name == kind]

    def cycle(
        self, count: int, *, until: int, places: Places | None = None, label: str = "ready"
    ) -> dict[str, list[str]]:
        """One look of the real loop at ``count`` issues; the issues per place they ran on.

        No delivery ends before ``until`` have started: a lane freed early
        would take one more issue, and the count would follow the clock.
        """
        where: dict[str, list[str]] = {}
        started, release, lock = threading.Semaphore(0), threading.Event(), threading.Lock()

        def deliver(chosen: object) -> None:
            args = self.wired.args_for(argparse.Namespace(), chosen)
            room = getattr(args, "rented", None)
            with lock:
                where.setdefault("hub" if room is None else room.node, []).append(chosen.external_id)
            started.release()
            release.wait(timeout=30)

        hub = places or Places(count=99, short="cores", free="99 cores")
        loop = BoardLoop(
            fetch=lambda: [
                issue(str(n), labels=("prio:1", label), body=f"## Expected files\n- src/m{n}.py\n")
                for n in range(1, count + 1)
            ],
            deliver=self.wired.releasing(deliver),
            on_event=lambda _k, _p: None,
            max_concurrent=self.wired.width(2),
            engine_lanes=self.wired.lanes,
            places=self.wired.places(lambda: hub, tuple),
        )
        look = threading.Thread(target=lambda: loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0))
        look.start()
        arrived = all(started.acquire(timeout=15) for _ in range(until))
        one_too_many = started.acquire(timeout=0.3)  # a moment for a lane past the limit to show
        release.set()
        look.join(timeout=15)
        assert (arrived, one_too_many) == (True, False), where
        return where


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Build a rig from a ``[lanes]`` text and a daily cap in dollars."""
    return lambda lanes, cap=100: Rig(tmp_path, monkeypatch, lanes, cap)


def _on_machines(where: dict[str, list[str]]) -> list[int]:
    return [len(where[name]) for name in sorted(where) if name != "hub"]


def test_ten_lanes_fill_four_rented_machines_three_three_three_one(rig) -> None:
    """AC1: ten lanes at a place whose machines hold three rent four, filled 3, 3, 3 and 1."""
    built = rig("[lanes]\nclaude-code = 1\n[lanes.trajrl]\nopencode = 10")
    where = built.cycle(14, until=11)
    assert len(where["hub"]) == 1
    assert _on_machines(where) == [3, 3, 3, 1]
    assert len(built.named("place.rented")) == 4


def test_an_idle_machine_goes_back_and_the_cap_refuses_the_next(rig) -> None:
    """AC2: idle for ten minutes goes back, a rent past the daily cap is refused, and all are traced."""
    built = rig("[lanes]\nclaude-code = 1\n[lanes.trajrl]\nopencode = 10", cap=2)
    where = built.cycle(14, until=7)
    assert _on_machines(where) == [3, 3]
    assert [event["machine"] for event in built.named("place.rented")] == ["fake-1", "fake-2"]
    assert [event["why"] for event in built.named("place.refused")] == ["today's cap is reserved"]
    tick = built.wired.ticking(lambda: None)
    built.now = rented_pool.IDLE_S - 1
    tick()
    assert built.named("place.returned") == []
    built.now = rented_pool.IDLE_S
    tick()
    assert [event["machine"] for event in built.named("place.returned")] == ["fake-1", "fake-2"]
    assert built.sandbox.live(prefix="dev-org-trajrl-") == []
    assert len(built.cap.settled) == 2


def test_the_hub_keeps_its_memory_rule_and_places_shows_each_place(rig, tmp_path, monkeypatch) -> None:
    """AC3: memory for two holds four hub lanes to two, rented lanes fill, and the view counts both."""
    built = rig("[lanes]\nclaude-code = 4\n[lanes.trajrl]\nopencode = 4")
    where = built.cycle(12, until=6, places=Places(count=2, short="memory", free="8 GiB"))
    assert len(where["hub"]) == 2
    assert _on_machines(where) == [3, 1]
    busy = [places_view.Place(name=name, lanes_busy=len(issues)) for name, issues in where.items()]
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(status_view, "read_overview", lambda _blocks: argparse.Namespace(now=None))
    monkeypatch.setattr(places_view, "hub_spend", lambda _now: places_view.Spend(0.0, None))
    monkeypatch.setattr(places_view, "hub_opencode_line", lambda _now: "")
    monkeypatch.setattr(places_view, "read_places", lambda _overview, **_spend: busy)
    shown: list[str] = []
    monkeypatch.setattr(places_view.cli_shell, "result", shown.append)
    assert places_view.places(argparse.Namespace(json=False)) == 0
    assert shown[-3:] == [
        "trajrl  4 of 4 lanes running, 2 machines",
        "  fake-1  3 running",
        "  fake-2  1 running",
    ]


def test_the_terminal_view_reads_the_rented_machines_too(rig, tmp_path, monkeypatch) -> None:
    """The terminal view's places document is the one ``places --json`` prints, machines and all."""
    built = rig("[lanes.trajrl]\nopencode = 1")
    built.cycle(3, until=3)
    now = datetime(2026, 12, 21, 12, tzinfo=UTC)
    overview = argparse.Namespace(now=now, repo="o/r", blocks={"running": []})
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(status_view, "read_overview", lambda _blocks: overview)
    monkeypatch.setattr(status_view, "overview_document", lambda _overview: {})
    monkeypatch.setattr(places_view, "hub_spend", lambda _now: places_view.Spend(0.0, None))
    shown: list[str] = []
    monkeypatch.setattr(places_view.cli_shell, "result", shown.append)
    assert places_view.places(argparse.Namespace(json=True)) == 0
    _status, document = command.read_documents()
    assert document == json.loads(shown[0])
    assert document["rented"] == [
        {
            "name": "trajrl",
            "lanes": {"asked": 1, "running": 0},
            "machines": [{"name": "fake-1", "running": 0}],
        }
    ]


def test_only_rented_lanes_named_keeps_the_hubs_own(rig) -> None:
    """Without counts for the hub it keeps its two lanes, and a pinned issue stays there."""
    built = rig("[lanes.trajrl]\nopencode = 3")
    where = built.cycle(6, until=2, label="engine:claude-code")
    assert {name: len(found) for name, found in where.items()} == {"hub": 2}
    assert built.wired.engine_of(issue("1")) is None
    assert built.named("place.rented") == []


def test_the_owners_login_never_gets_a_rented_lane(rig) -> None:
    """Claude Code runs on the owner's login, so a lane for it elsewhere is refused by name."""
    built = rig("[lanes]\nopencode = 1\n[lanes.trajrl]\nclaude-code = 2")
    assert built.wired.rented is None
    assert "owner's login" in str(built.named("place.refused")[0]["why"])


def test_a_machine_too_small_for_a_delivery_goes_back_at_once(rig) -> None:
    """A machine that holds nothing is refused, returned, and not rented again at the next look."""
    built = rig("[lanes.trajrl]\nopencode = 2")
    built.answer = HOLDS_THREE.replace("8\n", "0\n", 1)
    assert set(built.cycle(6, until=2)) == {"hub"}
    built.wired.ticking(lambda: None)()
    assert "short of cores" in str(built.named("place.refused")[0]["why"])
    assert len(built.named("place.rented")) == len(built.named("place.returned")) == 1


def test_the_loops_end_and_a_dead_loops_machines_are_given_back(rig) -> None:
    """No machine stays billed: not when the loop ends, nor when a loop died with one running."""
    built = rig("[lanes.trajrl]\nopencode = 1")
    built.cycle(3, until=3)
    built.wired.rented.give_back_left(
        [json.loads(line) for line in built.trace.read_text().splitlines()], alive=lambda _pid: True
    )
    assert built.named("place.returned") == []
    built.wired.closing(lambda: None)
    assert [event["why"] for event in built.named("place.returned")] == ["the loop ended"]
    left = [{"event_type": "place.rented", "payload": built.named("place.rented")[0]}]
    built.wired.rented.give_back_left(left, alive=lambda _pid: False)
    assert built.named("place.returned")[-1]["why"] == "left by a loop that is gone"


def test_a_machine_that_does_not_end_is_asked_again(rig, monkeypatch) -> None:
    """A failed return keeps the machine listed, because it is still billed."""
    built = rig("[lanes.trajrl]\nopencode = 1")
    built.cycle(3, until=3)
    end = built.sandbox.end

    def broken(_name: str) -> None:
        msg = "502"
        raise RuntimeError(msg)

    monkeypatch.setattr(built.sandbox, "end", broken)
    built.now = rented_pool.IDLE_S
    built.wired.ticking(lambda: None)()
    assert built.named("place.return_failed")[0]["why"] == "502"
    monkeypatch.setattr(built.sandbox, "end", end)
    built.now += rented_pool.RETURN_RETRY_S
    built.wired.ticking(lambda: None)()
    assert len(built.named("place.returned")) == 1


def test_the_smaller_of_the_two_daily_caps_counts(monkeypatch) -> None:
    """A place's cap never lifts the hub's own, and the go switch stays the hub's."""
    money = rented_places.PlaceMoney("trajrl", Decimal(1), Decimal(5), 3600)
    monkeypatch.delenv(GO_SWITCH, raising=False)
    monkeypatch.setenv(CAP_SETTING, "3")
    assert money.environ() == {GO_SWITCH: "", CAP_SETTING: "3"}
    monkeypatch.setenv(CAP_SETTING, "8")
    assert money.environ()[CAP_SETTING] == "5"
    monkeypatch.delenv(CAP_SETTING)
    assert money.environ()[CAP_SETTING] == "5"


@pytest.mark.parametrize("answer", ["", "8\n", "8\nMemAvailable:\n/dev/vda 1 1 9 1% /\n"])
def test_an_unreadable_measurement_is_never_guessed(answer: str) -> None:
    with pytest.raises(ValueError, match="measurement"):
        capacity.parse_machine(answer)


def test_the_rented_room_runs_the_delivery_and_hands_its_commit_back(rig, tmp_path) -> None:
    """The engine a rented lane gives the attempt works in the delivery's folder on the machine."""
    built = rig("[lanes]\nclaude-code = 1\n[lanes.trajrl]\nopencode = 1")
    hub, away = tmp_path / "hub", tmp_path / "away"

    def git(where: Path, *argv: str) -> str:
        who = ["-c", "user.name=e", "-c", "user.email=e@x"]
        done = subprocess.run(["git", *who, *argv], cwd=where, capture_output=True, text=True, check=True)
        return done.stdout.strip()

    hub.mkdir()
    git(hub, "init", "--quiet", "-b", "main")
    git(hub, "commit", "--quiet", "--allow-empty", "-m", "start")

    def engine(files: dict[str, bytes], argv: object, stdin: bytes) -> ExecResult:
        if list(argv) != ["engine"]:
            return measured(files, argv, stdin)
        # The room may add its own rules after the brief; tests/test_sandbox_engine.py covers those.
        assert files["/work/devorg-a-1/mandate.md"].startswith(b"do it")
        (tmp_path / "in").write_bytes(files["/work/devorg-a-1/in.bundle"])
        git(tmp_path, "clone", "--quiet", "in", "away")
        git(away, "checkout", "--quiet", "-B", "work")
        git(away, "commit", "--quiet", "--allow-empty", "-m", "done there")
        git(away, "bundle", "create", "--quiet", str(tmp_path / "out"), "HEAD")
        files["/work/devorg-a-1/out.bundle"] = (tmp_path / "out").read_bytes()
        return ExecResult(exit_code=0, timed_out=False, output_tail="")

    chosen = issue("7")
    assert built.wired.lanes.assign(chosen, ["claude-code"]) == "opencode@trajrl"
    room = built.wired.args_for(argparse.Namespace(), chosen).rented
    assert (room.node, built.wired.engine_of(chosen)) == ("trajrl›fake-1", "opencode")
    measured, built.run = built.run, engine
    task = Task(id="t-7", organization_id="o", project_id="p", title="Away")
    commit = room.engine().deliver_issue(task, Attempt(id="a-1", task_id="t-7"), "do it", "", str(hub))
    assert git(hub, "rev-parse", "HEAD") == commit
    assert git(hub, "log", "-1", "--format=%s") == "done there"
    assert built.sandbox.live(prefix="dev-org-") == ["fake-1"]  # the pool gives it back, not the delivery
    assert isinstance(room.engine().sandbox, LeasedRoom)
