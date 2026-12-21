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

from dev_org import cli_shell, cli_view, settings
from dev_org.agents import engine_settings, engine_spend
from dev_org.commands import status as _status

if TYPE_CHECKING:
    import argparse

#: The name the hub itself goes by in the view.
HUB = "hub"

#: The place a machine belongs to when its delivery named only the machine.
DEFAULT_PLACE = "remote"

#: The window a Claude Code spend cap counts over: five hours, as the adapter
#: counts it (t-GH-284).
SPEND_WINDOW = timedelta(hours=5)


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
    machine name is put under the default place.
    """
    if node is None or node in ("", HUB, "local"):
        return HUB
    if "›" in node:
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
    places: dict[str, Place] = {HUB: Place(name=HUB, lanes_at_once=_status.AT_ONCE, spend=spend)}
    for entry in overview.blocks["running"]:
        item = _status.entry_document(entry, overview)
        where = item.get("where")
        node = where.get("node") if isinstance(where, dict) else None
        name = where_of(node if isinstance(node, str) else None)
        place = places.setdefault(name, Place(name=name))
        place.lanes_busy += 1
        place.issues.append(int(str(item["issue"])))
    return list(places.values())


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
    events = engine_spend.read_events(settings.CONFIG_DIR / "follow.jsonl")
    cap = engine_settings.opencode_usd_per_day(settings.settings_table("opencode"))
    return opencode_spend_line(engine_spend.opencode_spend(events, engine_spend.oslo_day(now)), cap)


def places_document(overview: _status.Overview, places: list[Place]) -> dict[str, object]:
    """The places as one ``dev-org.view.v1`` document."""
    body = {
        "project": overview.repo,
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
    what was spent in the current window against the cap. ``--json`` prints
    the same facts as one ``dev-org.view.v1`` document.
    """
    overview = _status.read_overview([])
    found = read_places(overview, spend=hub_spend(overview.now))
    if getattr(args, "json", False):
        cli_shell.result(json.dumps(places_document(overview, found)))
        return 0
    lines = places_lines(found)
    lines.insert(3, hub_opencode_line(overview.now))  # under the hub's Claude Code spend
    for line in lines:
        cli_shell.result(line)
    return 0


__all__ = [
    "HUB",
    "Place",
    "Spend",
    "hub_spend",
    "places",
    "places_document",
    "places_lines",
    "read_places",
    "where_of",
]
