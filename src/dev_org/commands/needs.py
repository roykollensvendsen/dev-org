"""``dev-org needs``: what waits on the operator, alone (P14).

The NEEDS YOU block of the overview as a screen of its own: every item that
waits on the operator, each ending with the command that answers it. It reads
the same view model as ``dev-org status``, so the two never disagree, and
``--json`` prints that model as one ``dev-org.view.v1`` document.

The pull requests held for the operator with ``needs:human`` follow the block
(issue #1421), read the same way the Needs you screen of ``dev-org top`` reads
them, so a script or an agent sees what the screen shows.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org import cli_shell, cli_view
from dev_org.commands import status as _status
from dev_org.core.stall import watch as stall_watch
from dev_org.core.views.needs import open_needs
from dev_org.follow import needs as _held

if TYPE_CHECKING:
    import argparse

#: The line printed when no issue and no pull request waits on the operator.
NOTHING_WAITS = "Nothing waits on you."

MINUTES_AN_HOUR = 60
HOURS_A_DAY = 24


def held_items(overview: _status.Overview, prs: list[dict[str, object]]) -> list[dict[str, object]]:
    """The held pull requests as objects: ``pr``, ``title``, ``why`` and ``waiting_minutes``."""
    items: list[dict[str, object]] = []
    for _project, what, why, minutes in _held.held_rows(prs, now=overview.now, project=overview.repo):
        number, _, title = what.removeprefix("PR #").partition(" ")
        items.append({"pr": int(number), "title": title, "why": why, "waiting_minutes": minutes})
    return items


def _waited(minutes: int) -> str:
    """A wait in the largest whole units a person reads at a glance."""
    if minutes < MINUTES_AN_HOUR:
        return f"{minutes}m"
    hours, rest = divmod(minutes, MINUTES_AN_HOUR)
    if hours < HOURS_A_DAY:
        return f"{hours}h {rest}m" if rest else f"{hours}h"
    days, hours = divmod(hours, HOURS_A_DAY)
    return f"{days}d {hours}h" if hours else f"{days}d"


def held_lines(items: list[dict[str, object]]) -> list[str]:
    """The HELD FOR YOU block: each held pull request, why it waits and for how long."""
    if not items:
        return []
    lines = [f"HELD FOR YOU {len(items)}"]
    for item in items:
        minutes = item["waiting_minutes"]
        waited = _waited(minutes if isinstance(minutes, int) else 0)
        lines.append(f"PR #{item['pr']} {item['title']}")
        lines.append(f"  {item['why']}, waiting {waited}")
    return lines


def stall_lines(stalls: list[dict[str, object]]) -> list[str]:
    """The STALLED block: each open stall the stall watch named, its rule and age (issue #1606)."""
    if not stalls:
        return []
    lines = [f"STALLED {len(stalls)}"]
    for stall in stalls:
        minutes = stall["age_minutes"]
        age = _waited(minutes if isinstance(minutes, int) else 0)
        lines.append(f"{stall['subject']}  {stall['rule']}, stalled {age}")
    return lines


def idle_lines(spells: list[dict[str, object]]) -> list[str]:
    """The IDLE ON YOU block: each idle spell whose blocker waits on the owner (issue #3826)."""
    if not spells:
        return []
    lines = [f"IDLE ON YOU {len(spells)}"]
    for spell in spells:
        minutes = spell["age_minutes"]
        age = _waited(minutes if isinstance(minutes, int) else 0)
        named = " ".join(str(spell[key]) for key in ("blocker", "title") if spell.get(key))
        reason = f"{spell['reason']}; " if spell.get("reason") else ""
        lines.append(f"{named}  {reason}lanes idle: {spell['count']} issues wait on your decision, {age}")
    return lines


def needs_lines(overview: _status.Overview, items: list[dict[str, object]]) -> list[str]:
    """The text of the view: the NEEDS YOU block, held pull requests, stalls, idle spells, or nothing."""
    journal, spells = open_needs(overview.trace_records, overview.now)
    stalls = _held.merged_stalls(journal, stall_watch.open_stalls(overview.now))
    lines = [
        *_status.needs_you_lines(overview),
        *held_lines(items),
        *stall_lines(stalls),
        *idle_lines(spells),
    ]
    if not overview.blocks["needs_you"] and not items and not stalls and not spells:
        lines.append(NOTHING_WAITS)
    return lines


def needs_document(
    overview: _status.Overview, held: list[dict[str, object]] | None = None
) -> dict[str, object]:
    """The needs view as one ``dev-org.view.v1`` document, with the held pull requests under ``held``."""
    body = {"project": overview.repo, **_status.needs_body(overview), "held": held or []}
    return cli_view.view_document("needs", read_at=overview.now, body=body)


def needs(args: argparse.Namespace) -> int:
    """What waits on the operator, each item with the command that answers it.

    ``dev-org needs`` prints the overview's NEEDS YOU block alone: the
    question, the split or the stopped delivery, oldest first, then every
    open pull request held with ``needs:human``. ``--json`` prints the same
    items as one ``dev-org.view.v1`` document.
    """
    overview = _status.read_overview([])
    held = held_items(overview, _held.read_held_prs(overview.repo))
    if getattr(args, "json", False):
        cli_shell.result(json.dumps(needs_document(overview, held)))
        return 0
    for line in needs_lines(overview, held):
        cli_shell.result(line)
    return 0


__all__ = [
    "NOTHING_WAITS",
    "held_items",
    "held_lines",
    "idle_lines",
    "needs",
    "needs_document",
    "needs_lines",
    "stall_lines",
]
