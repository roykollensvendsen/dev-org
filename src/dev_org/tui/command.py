"""``dev-org top``: the terminal view, four levels to move between (issues #956, #957).

On a terminal it runs the demo's screens (:mod:`dev_org.tui.top`) on the world read from the
loop's trace (issue #1239). Off a terminal it hands the documents of ``dev-org status --json``
and ``dev-org places --json`` to :mod:`dev_org.tui.app`, which prints them once.
It lives in the view's own folder (ADR-DEV-036); :mod:`dev_org.commands.top` only names it for the CLI.
"""

from __future__ import annotations

import json
import platform
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli_shell, cli_view
from dev_org.commands import places as _places
from dev_org.commands import status as _status
from dev_org.state import forms
from dev_org.tui import app, model, real_world
from dev_org.tui.top import DevOrgTop

if TYPE_CHECKING:
    import argparse

    from dev_org.tui.world import World


def read_documents() -> tuple[dict[str, object], dict[str, object]]:
    """The status and places documents, exactly as their ``--json`` prints them."""
    overview = _status.read_overview([])
    spend = _places.hub_spend(datetime.now().astimezone())
    found = _places.read_places(overview, spend=spend)
    return _status.overview_document(overview), _places.places_document(overview, found)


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
        "disk_gb": _free_gb(forms.state_dir()),
        "mem_gb": free_memory_gb(),
    }
    now = datetime.now().astimezone()
    return cli_view.view_document("health", read_at=now, body={"hub": {}, "machines": [machine]})


def read_trace(path: Path) -> list[dict[str, object]]:
    """Every readable event of the loop's trace; an unreadable line is skipped."""
    if not path.is_file():
        return []
    records: list[dict[str, object]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def live_world(trace: Path | None = None) -> World:
    """The moved screens' world, read from the trace the loop writes (issue #1239)."""
    records = read_trace(trace or forms.config_dir() / "follow.jsonl")
    lanes = len(real_world.running(records))
    return model.real_world(records, now=datetime.now().astimezone(), lanes=lanes)


def top(args: argparse.Namespace) -> int:
    """Follow dev-org in a terminal view, on the approved demo's screens.

    On a terminal it runs the moved screens on the world read from the
    loop's trace, read again every two seconds (issue #1239). Off a
    terminal it prints the overview once.
    """
    del args
    width = cli_view.view_width()
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        status, places = read_documents()
        pen = app.Pen(width=width, colour=False, ascii_marks=cli_view.ascii_marks())
        for line in app.draw(model.Top(status=status, places=places, health=read_health()), pen):
            cli_shell.result(line)
        return 0
    DevOrgTop(live_world(), refresh=live_world).run()
    return 0
