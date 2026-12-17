# ruff: noqa: T201, INP001 - a script run by hand that prints what it measures
"""Press Enter on every row of every screen of ``dev-org top`` on the real trace.

Run from a checkout of the change: ``uv run --all-extras python <this file>``.
It prints ``ok`` per screen and ``CRASH`` with the path of keys and the end of
the traceback for each distinct crash. The app gets ``refresh=`` so it rereads
the trace; without it the view runs the demo's simulation and crashes falsely.
"""

from __future__ import annotations

import asyncio
import traceback

from textual.widgets import DataTable

from dev_org.state import forms
from dev_org.tui import trace_tail
from dev_org.tui.command import world_from
from dev_org.tui.top import DevOrgTop

TAIL = trace_tail.TraceTail(forms.config_dir() / "follow.jsonl")
STARTS = [[], ["2"], ["3"], ["4"], ["5"], ["6"], ["enter"]] + [["enter"] + ["tab"] * n for n in range(1, 5)]
ROWS = 12


async def probe(path: list[str]) -> tuple[str, int, str | None]:
    """Open the view, press the keys, and return the screen, its rows and any crash."""
    app = DevOrgTop(world_from(TAIL), refresh=lambda: world_from(TAIL))
    try:
        async with app.run_test(size=(170, 45)) as pilot:
            await pilot.pause(0.3)
            for key in path:
                await pilot.press(key)
                await pilot.pause(0.25)
            await pilot.pause(0.3)
            table = app.focused
            rows = table.row_count if isinstance(table, DataTable) else 0
            return type(app.screen).__name__, rows, None
    except Exception as error:  # noqa: BLE001 - every crash is the finding
        return "", 0, "".join(traceback.format_exception(error)[-3:])[-400:]


async def main() -> None:
    """Sweep every start screen and its first rows."""
    seen: set[str] = set()
    for start in STARTS:
        screen, rows, error = await probe(start)
        if error:
            print("CRASH", start, error)
            continue
        for row in range(min(rows, ROWS)):
            path = [*start, *["down"] * row, "enter"]
            _, _, error = await probe(path)
            if error and error not in seen:
                seen.add(error)
                print("CRASH", path, error)
        print("ok", start, screen, rows)


asyncio.run(main())
