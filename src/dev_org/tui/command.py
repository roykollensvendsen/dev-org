"""``dev-org top``: the terminal view, four levels to move between (issues #956, #957).

It hands the documents of ``dev-org status --json`` and ``dev-org places --json`` to
:mod:`dev_org.tui.app`, which draws them and answers each key; off a terminal it prints them once.
It lives in the view's own folder (ADR-DEV-036); :mod:`dev_org.commands.top` only names it for the CLI.
"""

from __future__ import annotations

import os
import platform
import shutil
import sys
import tempfile
import termios
import tty
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli_shell, cli_view
from dev_org.commands import places as _places
from dev_org.commands import status as _status
from dev_org.state import forms
from dev_org.tui import app, model

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

#: The bytes a terminal sends for each key the view names.
_KEYS = {
    b"\r": "enter",
    b"\n": "enter",
    b"\t": "tab",
    b"\x1b[Z": "shift-tab",
    b"\x1b": "esc",
    b"\x1b[A": "up",
    b"\x1b[B": "down",
    b"\x03": "ctrl-c",
}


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


def _read_key() -> str:
    data = os.read(sys.stdin.fileno(), 8)
    return _KEYS.get(data, data.decode("utf-8", "replace"))


def run(read: Callable[[], tuple[dict[str, object], dict[str, object]]], *, rows: int, columns: int) -> int:
    """The interactive loop: draw, read one key, move, until ``q``."""
    status, places = read()
    top = model.Top(status=status, places=places, health=read_health())
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    pen = app.Pen(width=columns, colour=cli_view.colour_allowed(), ascii_marks=cli_view.ascii_marks())
    try:
        tty.setcbreak(fd)
        sys.stdout.write("\033[?1049h\033[?25l")
        while not top.quit:
            lines = app.draw(top, pen)[: max(rows, 1)]
            sys.stdout.write("\033[H\033[2J" + "\r\n".join(lines))
            sys.stdout.flush()
            key = _read_key()
            if key == "r":
                status, places = read()
                top = replace(top, status=status, places=places, health=read_health())
                continue
            top = app.press(top, key)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        sys.stdout.write("\033[?25h\033[?1049l")
        sys.stdout.flush()
    return 0


def top(args: argparse.Namespace) -> int:
    """Follow dev-org in a terminal view: overview, board, issue, session.

    Enter opens the picked row one level in and Esc goes back out; the path
    stands on the top line and a key bar on every screen names each key and
    the command it runs. Off a terminal it prints the overview once.
    """
    del args
    width = cli_view.view_width()
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        status, places = read_documents()
        pen = app.Pen(width=width, colour=False, ascii_marks=cli_view.ascii_marks())
        for line in app.draw(model.Top(status=status, places=places, health=read_health()), pen):
            cli_shell.result(line)
        return 0
    size = os.get_terminal_size()
    return run(read_documents, rows=size.lines, columns=size.columns)
