"""Moving on the Now tab and opening a flow cost at most 100 ms of CPU a key (issue #1824, TUI-17)."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import timedelta
from typing import TYPE_CHECKING

from textual.widgets import DataTable

from dev_org.tui import now_flow, screens
from dev_org.tui.tests.test_top_key_speed import _app
from dev_org.tui.tests.test_top_live_refresh import NOW, _write_big

if TYPE_CHECKING:
    import pathlib

LIMIT = 0.1


def _started(path: pathlib.Path, issues: int) -> None:
    """The big trace with ``issues`` started issues, each picked and let go of several times."""
    _write_big(path, 300_000)
    lines = []
    for n in range(issues):
        for k in range(4):
            at = (NOW - timedelta(minutes=50 - k * 10)).isoformat()
            task, payload = f"t-GH-{1000 + n}", {"title": f"Started issue {n}"}
            ended = {"reason": "left a draft", **payload}
            for kind, body in (("loop.picked", payload), ("delivery.ended", ended)):
                lines.append({"event_type": kind, "occurred_at": at, "task_id": task, "payload": body})
    with path.open("a", encoding="utf-8") as handle:
        handle.writelines(json.dumps(line) + "\n" for line in lines)


def test_moving_between_started_issues_and_opening_a_flow_is_quick(tmp_path: pathlib.Path) -> None:
    _started(tmp_path / "follow.jsonl", 40)
    app = _app(tmp_path)

    async def run() -> tuple[dict[str, float], list[str], str]:
        took: dict[str, float] = {}
        async with app.run_test(size=(120, 50)) as pilot:
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            assert isinstance(app.screen, screens.ProjectScreen)
            keys = [str(k.value) for k in app.screen.query_one("#now_t", DataTable).rows]
            for i, key in enumerate(("down", "down", "up", "enter")):
                cpu = time.process_time()
                await pilot.press(key)
                await pilot.pause()
                took[f"{i}:{key}"] = time.process_time() - cpu
            return took, keys, type(app.screen).__name__

    took, keys, shown = asyncio.run(run())
    assert keys, "the Now tab shows the started issues"
    assert all(k.startswith("f") for k in keys), keys
    assert shown == now_flow.FlowScreen.__name__
    assert max(took.values()) <= LIMIT, took
