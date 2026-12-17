# ruff: noqa: T201, INP001 - a script run by hand that prints what it measures
"""Time start-up and each key of ``dev-org top`` on the owner's real trace.

Run from a checkout of the change: ``uv run --all-extras python <this file>``.
The target is every key within 0.2 s; the last line also times a key pressed
while a refresh runs, which must not wait for it.
"""

from __future__ import annotations

import asyncio
import time

from dev_org.state import forms
from dev_org.tui import trace_tail
from dev_org.tui.command import world_from
from dev_org.tui.top import DevOrgTop

KEYS = ["enter", "tab", "tab", "tab", "escape", "2", "3", "4", "1"] * 2


async def main() -> None:
    """Time start-up, each key, and a key during a refresh."""
    started = time.monotonic()
    tail = trace_tail.TraceTail(forms.config_dir() / "follow.jsonl")
    app = DevOrgTop(world_from(tail), refresh=lambda: world_from(tail))
    async with app.run_test(size=(170, 45)) as pilot:
        await pilot.pause(0.1)
        print("ready after", round(time.monotonic() - started, 2), "s")
        worst = 0.0
        for key in KEYS:
            pressed = time.monotonic()
            await pilot.press(key)
            await pilot.pause(0)
            took = time.monotonic() - pressed
            worst = max(worst, took)
            print(key, type(app.screen).__name__, round(took, 2))
            await pilot.pause(0.4)
        await pilot.pause(5)
        pressed = time.monotonic()
        await pilot.press("tab")
        await pilot.pause(0)
        during = round(time.monotonic() - pressed, 2)
        print("slowest key", round(worst, 2), "s; key during refresh", during, "s")


asyncio.run(main())
