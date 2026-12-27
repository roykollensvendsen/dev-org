"""``dev-org top``: the terminal view, four levels to move between (issues #956, #957).

On a terminal it runs the demo's screens (:mod:`dev_org.tui.top`) on the world built from the
``follow`` view document (issues #1239, #1342): the view never reads the trace itself (TUI-1).
Off a terminal it hands the documents of ``dev-org status --json``
and ``dev-org places --json`` to :mod:`dev_org.tui.app`, which prints them once.
It lives in the view's own folder (ADR-DEV-036); :mod:`dev_org.cli` registers it directly.
"""

from __future__ import annotations

import platform
import shutil
import sys
import tempfile
import tomllib
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli_shell, cli_view
from dev_org import settings as _settings
from dev_org.commands import file_slots
from dev_org.commands import follow as _follow
from dev_org.commands import places as _places
from dev_org.commands import status as _status
from dev_org.core.flow.issue_flow import FlowReader
from dev_org.follow import needs
from dev_org.follow.trace_tail import Follower
from dev_org.settings import load_limits
from dev_org.state import forms
from dev_org.tui import app, model, node_lanes, now_flow, real_world
from dev_org.tui.top import DevOrgTop
from dev_org.tui.trace_fold import TraceFold

if TYPE_CHECKING:
    import argparse
    import subprocess
    from collections.abc import Callable

    from dev_org.tui.world import World


def read_documents() -> tuple[dict[str, object], dict[str, object]]:
    """The status and places documents, exactly as their ``--json`` prints them."""
    overview = _status.read_overview([])
    spend = _places.hub_spend(datetime.now().astimezone())
    found = _places.read_places(overview, spend=spend)
    places = _places.places_document(overview, found, _places.rented_now(found))
    return _status.overview_document(overview), places


_GB = 1024**3


def _free_gb(path: Path) -> float | None:
    """Free space under a folder in GB, or None when it cannot be read."""
    try:
        return round(shutil.disk_usage(path).free / _GB, 1)
    except OSError:
        return None


def free_memory_gb(meminfo: Path = Path("/proc/meminfo")) -> float | None:
    """Memory the kernel can still hand out, in GB, or None off Linux."""
    try:
        for line in meminfo.read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                return round(int(line.split()[1]) * 1024 / _GB, 1)
    except OSError, ValueError, IndexError:
        return None
    return None


def read_health() -> dict[str, object]:
    """The health document: this machine's free /tmp, disk and memory.

    The disk is the one dev-org keeps its state on; the hub's last merge and
    failed streak are not read here yet, so the view leaves them out.
    """
    machine = {
        "name": platform.node() or "this machine",
        "tmp_gb": _free_gb(Path(tempfile.gettempdir())),
        "tmp_slots_pct": file_slots.used_percent(),  # issue #4644
        "disk_gb": _free_gb(forms.state_dir()),
        "mem_gb": free_memory_gb(),
    }
    now = datetime.now().astimezone()
    return cli_view.view_document("health", read_at=now, body={"hub": {}, "machines": [machine]})


#: The live screens' figures, kept so a refresh reads only the new records (issue #5215).
KEPT = TraceFold()
_FOLLOWER = Follower(KEPT)


def world_from(
    follow: dict[str, object],
    now: datetime | None = None,
    held: list[dict[str, object]] | None = None,
    stalls: list[dict[str, object]] | None = None,
) -> World:
    """The moved screens' world from a ``follow`` view document (TUI-1, issue #1342).

    ``held`` adds the pull requests held for the operator to Needs you (issue #1419),
    and ``stalls`` the open stalls the stall watch names (issue #1658).
    """
    moment = now or datetime.now().astimezone()
    found = follow.get("records")
    # The trace reader keeps only mappings; filtering them again walked them all (issue #5215).
    records: list[dict[str, object]] = found if isinstance(found, list) else []
    _FOLLOWER.catch_up(records)
    kept = KEPT
    # The hub's lanes are the configured ones, never fewer than are busy and never
    # none: a loop with nothing running still has its lanes, free.
    lanes = max(len(real_world.busy_lanes(kept, now=moment)), _configured_lanes(), 1)
    world = node_lanes.add_nodes(
        real_world.from_kept(kept, now=moment, lanes=lanes), kept.sent, _configured_nodes()
    )
    from_trace, spells = needs.trace_needs(records, moment)
    idle = needs.idle_rows(kept.idle, moment, held=held or [], project="dev-org")
    world.needs = [
        *needs.held_rows(held or [], now=moment, project="dev-org"),
        *idle,
        *needs.stall_rows(needs.merged_stalls(from_trace, stalls or []), project="dev-org"),
        *needs.spell_rows(spells, project="dev-org", shown=frozenset(row[1] for row in idle)),
        *world.needs,
    ]
    return world


def live(
    read: Callable[[datetime], dict[str, object]],
    now: datetime | None = None,
    held: Callable[[], list[dict[str, object]]] | None = None,
    stalls: Callable[[datetime], list[dict[str, object]]] | None = None,
) -> World:
    """The world from the follow document, the held pull requests and the open stalls at ``now``."""
    moment = now or datetime.now().astimezone()
    return world_from(read(moment), moment, held() if held else None, stalls(moment) if stalls else None)


def _configured_nodes() -> list[node_lanes.NodeRow]:
    """The settings' ssh nodes (issue #1729), or none when the settings cannot be read."""
    try:
        return node_lanes.configured(
            tomllib.loads(_settings.PROJECT_SETTINGS_FILE.read_text(encoding="utf-8"))
        )
    except OSError, ValueError:  # no or a malformed settings file; the view still draws
        return []


def _configured_lanes() -> int:
    """The loop's ``[limits] running_at_once``, or 0 when the settings cannot be read."""
    try:
        return int(load_limits().running_at_once)
    except ValueError:  # an unreadable or malformed settings file; the view still draws
        return 0


def live_world(trace: Path | None = None, now: datetime | None = None) -> World:
    """The moved screens' world from the follow document of the loop's trace (issue #1239)."""
    return live(_follow.follow_reader(trace), now)


def top(args: argparse.Namespace) -> int:
    """Follow dev-org in a terminal view, on the approved demo's screens.

    On a terminal it runs the moved screens on the world built from the
    follow document, read again every two seconds. Off a terminal it
    prints the overview once.
    """
    del args
    width = cli_view.view_width()
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        status, places = read_documents()
        pen = app.Pen(width=width, colour=False, ascii_marks=cli_view.ascii_marks())
        for line in app.draw(model.Top(status=status, places=places, health=read_health()), pen):
            cli_shell.result(line)
        return 0
    # One reader lives as long as the view, so each refresh reads only new lines (issue #1339).
    # The first screen draws before the trace is read: reading it took 2 s, so the
    # view starts empty and the first refresh, begun at once, fills it (issue #1391).
    read = _follow.follow_reader()
    held = needs.reused(needs.read_held_prs)
    flows = FlowReader(_follow.trace_path())
    view = DevOrgTop(
        world_from({}),
        refresh=lambda: with_flows(live(read, held=held, stalls=needs.read_open_stalls), flows),
    )
    view.release_hold = releaser(held)
    view.run()
    return 0


def with_flows(world: World, reader: FlowReader, now: datetime | None = None) -> World:
    """The world with every started issue's flow for the Now tab, read anew (issue #1824)."""
    moment = now or datetime.now().astimezone()
    world.flows = tuple(now_flow.row_of(f, moment.tzinfo) for f in reader.read(moment))
    return world


def releaser(
    held: needs.Reused, run: Callable[..., subprocess.CompletedProcess[str]] | None = None
) -> Callable[[int], bool]:
    """Release a held pull request and forget it, so its row leaves at the next read (issue #1440)."""

    def release(number: int) -> bool:
        if not needs.release_hold(number, run=run):
            return False
        held.forget(number)
        return True

    return release
