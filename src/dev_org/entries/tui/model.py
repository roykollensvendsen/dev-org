"""What ``dev-org top`` stands on: the position and what the documents say (issue #957).

The position (level, picked rows, table and filters) and the reading of the
status, places and health documents live here, apart from the keys and the
drawing in :mod:`dev_org.entries.tui.app`, so each stays short enough to read.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.entries.tui import health as health_view
from dev_org.entries.tui import real_world as real_world_builder

if TYPE_CHECKING:
    from datetime import datetime, tzinfo

    from dev_org.entries.tui.world import World

#: The four levels, outermost first.
LEVELS = ("overview", "board", "issue", "session")

#: The machine screen, reached one level in from the overview's health line.
MACHINES = "machines"

#: The blocks of the status document, in the order the board lists them.
BOARD_BLOCKS = ("running", "checking", "next", "today")

#: The order of attention on the board: what needs a hand comes first.
ATTENTION = {"failed": 0, "needs you": 1, "quiet": 2, "partial": 3}

#: The tables each screen's Tab moves between; a single table stays put.
SCREEN_TARGETS = {
    "overview": ("project", "place"),
    "board": ("issues",),
    "issue": ("issue",),
    "session": ("session",),
    MACHINES: ("machines",),
}


@dataclass(frozen=True)
class Key:
    """One key on the key bar: what to press, what it does, the command behind it."""

    key: str
    does: str
    command: str


@dataclass(frozen=True)
class Top:
    """Where the operator stands: the level, the picked row, the table and the filter.

    ``rows[depth]`` is the row picked on that level; on the overview the
    ``rows[0]`` also picks the row on the active table, project or place.
    ``target`` names which table of the current screen Tab stands on, and the
    project and place filters narrow the board.
    """

    status: dict[str, object]
    places: dict[str, object]
    health: dict[str, object] = field(default_factory=dict)
    depth: int = 0
    screen: str | None = None
    rows: tuple[int, ...] = (0, 0, 0, 0)
    machines_row: int = 0
    note: str = ""
    quit: bool = field(default=False)
    target: int = 0
    project_filter: str | None = None
    place_filter: str | None = None

    @property
    def level(self) -> str:
        """The name of the level the operator stands on, the machine screen included."""
        return self.screen or LEVELS[self.depth]


# -------------------------------------------------------------- the model


def body(document: dict[str, object]) -> dict[str, object]:
    """The body of a view document, or the document itself when it has none."""
    found = document.get("body", document)
    return found if isinstance(found, dict) else {}


def as_dict(value: object) -> dict[str, object]:
    """The value when it is a mapping, else an empty one."""
    return value if isinstance(value, dict) else {}


def as_list(value: object) -> list[dict[str, object]]:
    """The mappings in a list, or none when the value is not a list."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def project(top: Top) -> str:
    """The project the status document is about."""
    return str(body(top.status).get("project") or "dev-org")


def places_of(top: Top) -> list[str]:
    """The names of the places work runs on, hub first, as the places doc lists them."""
    return [str(place.get("name")) for place in as_list(body(top.places).get("places"))]


def projects_of(top: Top) -> list[str]:
    """The projects the status document is about; one today, a list for later."""
    return [project(top)]


def place_of(item: dict[str, object]) -> str:
    """The place an issue runs on, from its ``where`` node (the places rule).

    Deferred so the pure draw module never pulls the service stack in at import.
    """
    where = as_dict(item.get("where"))
    node = where.get("node")
    from dev_org.entries.commands import places as _places  # noqa: PLC0415

    return _places.where_of(node if isinstance(node, str) else None)


def board_items(top: Top) -> list[dict[str, object]]:
    """Every issue the status document names, needing a hand first, then by block.

    The project and place filters narrow the list: a project filter keeps only
    the issues of that project, and a place filter only those running on that
    place; an issue with no place counts as the hub (the places rule).
    """
    blocks = as_dict(body(top.status).get("blocks"))
    seen: dict[object, dict[str, object]] = {}
    for name in BOARD_BLOCKS:
        for item in as_list(as_dict(blocks.get(name)).get("items")):
            seen.setdefault(item.get("issue"), item)
    for item in as_list(as_dict(body(top.status).get("needs_you")).get("items")):
        seen[item.get("issue")] = item
    items = sorted(seen.values(), key=lambda item: ATTENTION.get(str(item.get("state")), 9))
    if top.project_filter is not None:
        items = [item for item in items if project(top) == top.project_filter]
    if top.place_filter is not None:
        items = [item for item in items if place_of(item) == top.place_filter]
    return items


def pause(top: Top) -> tuple[str, str] | None:
    """Why the loop paused itself and what frees it, or None when it runs.

    The health document names the pause; the status document's own loop
    state counts too, so a pause shows even before health is read.
    """
    hub = health_view.hub_health(top.health)
    if hub.paused:
        return hub.pause, hub.pause_frees
    loop = as_dict(body(top.status).get("loop"))
    if loop.get("state") == "paused":
        return str(loop.get("cause") or "the loop paused itself"), ""
    return None


def pause_rows(top: Top) -> int:
    """How many rows the board's flow holds before its issues: one for a pause."""
    return 1 if pause(top) else 0


def picked_issue(top: Top) -> dict[str, object] | None:
    """The issue picked on the board, which the inner levels show.

    A paused loop holds the board's first row, so the pause is picked first
    and no issue is picked while it is.
    """
    items = board_items(top)
    index = top.rows[1] - pause_rows(top)
    if not items or index < 0:
        return None
    return items[min(index, len(items) - 1)]


def on_pause_row(top: Top) -> bool:
    """Whether the board's picked row is the loop's pause."""
    return top.level == "board" and pause_rows(top) == 1 and top.rows[1] == 0


def counts(top: Top) -> dict[str, int]:
    """How many issues on the board run, need a hand, failed and are done."""
    counts = {"running": 0, "needs you": 0, "failed": 0, "done": 0}
    for item in board_items(top):
        state = str(item.get("state"))
        if state in counts:
            counts[state] += 1
    blocks = as_dict(body(top.status).get("blocks"))
    today = as_dict(blocks.get("today"))
    counts["failed"] = max(counts["failed"], int(str(today.get("failed") or 0)))
    return counts


def overview_rows() -> tuple[str, ...]:
    """The rows the overview's project table can stand on: the hub, then the stalls."""
    return ("hub", "health")


def clamp_row(row: int, size: int) -> int:
    """A row index kept within a table of ``size`` rows, at least row zero."""
    return max(0, min(row, max(size - 1, 0)))


def real_world(
    records: list[dict[str, object]],
    *,
    now: datetime,
    lanes: int,
    project: str = "dev-org",
    zone: tzinfo | None = None,
) -> World:
    """The demo's world filled from dev-org's own trace, for the moved screens (issue #1239).

    Times are shown in ``zone``, the machine's local zone when None (issue #1338).
    """
    return real_world_builder.build(records, now=now, lanes=lanes, project=project, zone=zone)


def machines(top: Top) -> list[health_view.Machine]:
    """The machines to show in the machine screen, short of room first."""
    return health_view.machines(top.health)
