"""``dev-org places``: where work runs, how busy each place is, and its spend (P14).

A place is anywhere machines run (ADR-DEV-030). This view names each place
work runs on as ``hub`` for the hub itself, or ``place›machine`` for a
machine elsewhere, with the lanes busy there and the spend against the cap.
It reads the same view model as ``dev-org status``: a running delivery's
node, journalled on its ``session.started`` event, says where it runs.
``--json`` prints the same facts as one ``dev-org.view.v1`` document.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.entries.cli import cli_shell, cli_view
from dev_org.entries.commands import status as _status
from dev_org.service import settings
from dev_org.service.delivery import engine_facts
from dev_org.service.hosts import machines_choice

if TYPE_CHECKING:
    import argparse

    from dev_org.core.run.machines.places_door import RentedMachines

#: The name the hub itself goes by in the view.
HUB = "hub"

#: The place a machine belongs to when its delivery named only the machine.
DEFAULT_PLACE = "remote"

#: The window a Claude Code spend cap counts over: five hours, as the adapter
#: counts it (t-GH-284).
SPEND_WINDOW = timedelta(hours=5)

#: The rented-machines reader the composition root picked (issue #4274): the
#: core's ``places_door`` contract, fulfilled by the choice in ``machines_choice``.
RENTED: RentedMachines = machines_choice.rented_machines()


@dataclass(frozen=True)
class Spend:
    """What was spent in the current window, against the cap when one is set."""

    spent_usd: float | None
    cap_usd: float | None
    window_hours: int = SPEND_WINDOW.seconds // 3600


@dataclass
class Place:
    """One place work runs: its name, the lanes busy there, and its spend."""

    name: str
    lanes_busy: int = 0
    lanes_at_once: int | None = None
    issues: list[int] = field(default_factory=list)
    spend: Spend = field(default_factory=lambda: Spend(spent_usd=None, cap_usd=None))


def where_of(node: str | None) -> str:
    """The place a delivery runs on: ``hub``, or ``place›machine``.

    A node already written as ``place›machine`` keeps its place; a bare
    machine name is put under the default place. A delivery on a rented place
    names the place alone; its machine is made later and is in the trace.
    """
    if node is None or node in ("", HUB, "local"):
        return HUB
    if "›" in node or node == RENTED.name:
        return node
    return f"{DEFAULT_PLACE}›{node}"


def hub_spend(now: datetime) -> Spend:
    """The hub's Claude Code spend in the current window, and its cap.

    Read from the spend ledger the adapter keeps (one ``<iso> <usd>`` line per
    delivery). An unreadable ledger is an unknown spend, never zero.
    """
    cap = settings.claude_code_budget()
    try:
        lines = settings.claude_spend_ledger().read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return Spend(spent_usd=0.0, cap_usd=cap)
    except OSError:
        return Spend(spent_usd=None, cap_usd=cap)
    cutoff = now - SPEND_WINDOW
    spent = 0.0
    for line in lines:
        iso, _, usd = line.partition(" ")
        try:
            at = datetime.fromisoformat(iso)
            value = float(usd)
        except ValueError:
            continue
        if at.tzinfo is None:
            at = at.astimezone()
        if at >= cutoff:
            spent += value
    return Spend(spent_usd=round(spent, 4), cap_usd=cap)


def read_places(overview: _status.Overview, *, spend: Spend) -> list[Place]:
    """Every place work runs on, the hub first, from the overview's running lanes."""
    counted = sum(engine_facts.lane_counts(settings.settings_table("lanes")).values())
    places: dict[str, Place] = {HUB: Place(name=HUB, lanes_at_once=counted or _status.AT_ONCE, spend=spend)}
    for entry in overview.blocks["running"]:
        item = _status.entry_document(entry, overview)
        where = item.get("where")
        node = where.get("node") if isinstance(where, dict) else None
        name = where_of(node if isinstance(node, str) else None)
        place = places.setdefault(name, Place(name=name))
        place.lanes_busy += 1
        place.issues.append(int(str(item["issue"])))
    return list(places.values())


@dataclass(frozen=True)
class Rented:
    """One rented place: the lanes asked for there, and the machines behind them (issue #2575)."""

    name: str
    asked: int
    #: The deliveries running there, also one whose machine is not made yet or already gone.
    running: int
    #: Each machine the place has now, and how many deliveries run on it.
    machines: dict[str, int]


def read_rented(places: list[Place], events: list[dict[str, object]]) -> list[Rented]:
    """Every place the settings ask lanes at, idle machines and all, from the trace."""
    asked = engine_facts.place_lane_counts(settings.settings_table("lanes"))
    return [_rented(name, sum(counts.values()), places, events) for name, counts in asked.items()]


def rented_now(places: list[Place]) -> list[Rented]:
    """The rented places as the hub's own trace has them now, for every view that shows them."""
    return read_rented(places, engine_facts.read_events(settings.CONFIG_DIR / "follow.jsonl"))


def _rented(name: str, asked: int, places: list[Place], events: list[dict[str, object]]) -> Rented:
    issues = [f"GH-{issue}" for place in places if place.name == name for issue in place.issues]
    machines = {
        machine: issues.count(str(rented.get("external_id")))
        for machine, rented in RENTED.open_machines(events, name).items()
    }
    return Rented(name=name, asked=asked, running=len(issues), machines=machines)


def rented_lines(rented: list[Rented]) -> list[str]:
    """Each rented place on one line, then one line per machine."""
    lines = []
    for place in rented:
        count = len(place.machines)
        lines.append(f"{place.name}  {place.running} of {place.asked} lanes running, {count} machines")
        lines.extend(f"  {machine}  {running} running" for machine, running in place.machines.items())
    return lines


def _spend_text(spend: Spend) -> str:
    spent = "unknown" if spend.spent_usd is None else f"{spend.spent_usd:.2f}"
    cap = "no cap" if spend.cap_usd is None else f"cap {spend.cap_usd:.2f} USD"
    return f"spent {spent} USD in {spend.window_hours}h, {cap}"


def places_lines(places: list[Place]) -> list[str]:
    """The places as a person reads them, one place on two lines."""
    lines = [f"PLACES {len(places)}"]
    for place in places:
        of = f" of {place.lanes_at_once}" if place.lanes_at_once is not None else ""
        issues = " ".join(f"#{number}" for number in place.issues)
        lines.append(f"{place.name}  {place.lanes_busy}{of} lanes busy{'  ' + issues if issues else ''}")
        lines.append(f"  {_spend_text(place.spend)}")
    return lines


def opencode_spend_line(spent_usd: float, cap_usd: float | None) -> str:
    """OpenCode's spend today against its daily cap, beside the Claude Code spend (issue #2545)."""
    cap = "no cap" if cap_usd is None else f"cap {cap_usd:.2f} USD a day"
    return f"  opencode spent {spent_usd:.2f} USD today, {cap}"


def hub_opencode_line(now: datetime) -> str:
    """The hub's OpenCode spend line, read from the trace and the ``[opencode]`` settings."""
    events = engine_facts.read_events(settings.CONFIG_DIR / "follow.jsonl")
    cap = engine_facts.opencode_usd_per_day(settings.settings_table("opencode"))
    return opencode_spend_line(engine_facts.opencode_spend(events, engine_facts.oslo_day(now)), cap)


def places_document(
    overview: _status.Overview, places: list[Place], rented: list[Rented]
) -> dict[str, object]:
    """The places as one ``dev-org.view.v1`` document."""
    body = {
        "project": overview.repo,
        "rented": [
            {
                "name": place.name,
                "lanes": {"asked": place.asked, "running": place.running},
                "machines": [{"name": name, "running": count} for name, count in place.machines.items()],
            }
            for place in rented
        ],
        "places": [
            {
                "name": place.name,
                "lanes": {"busy": place.lanes_busy, "at_once": place.lanes_at_once},
                "issues": place.issues,
                "spend": {
                    "spent_usd": place.spend.spent_usd,
                    "cap_usd": place.spend.cap_usd,
                    "window_hours": place.spend.window_hours,
                },
            }
            for place in places
        ],
    }
    return cli_view.view_document("places", read_at=overview.now, body=body)


def places(args: argparse.Namespace) -> int:
    """Where work runs: each place, the lanes busy there, and spend against the cap.

    ``dev-org places`` names the hub and every other place a running delivery
    is on, as ``hub`` or ``place›machine``, with how many lanes are busy and
    what was spent in the current window against the cap. A rented place the
    settings ask lanes at also shows the lanes asked for, those running and
    the machines behind them. ``--json`` prints the same facts as one
    ``dev-org.view.v1`` document.
    """
    overview = _status.read_overview([])
    found = read_places(overview, spend=hub_spend(overview.now))
    rented = rented_now(found)
    if getattr(args, "json", False):
        cli_shell.result(json.dumps(places_document(overview, found, rented)))
        return 0
    lines = places_lines(found)
    lines.insert(3, hub_opencode_line(overview.now))  # under the hub's Claude Code spend
    lines += rented_lines(rented)
    for line in lines:
        cli_shell.result(line)
    return 0


__all__ = [
    "HUB",
    "Place",
    "Rented",
    "Spend",
    "hub_spend",
    "places",
    "places_document",
    "places_lines",
    "read_places",
    "read_rented",
    "rented_lines",
    "rented_now",
    "where_of",
]
