"""The Stats tab reads every window once and switches window at once (issue #5218)."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from textual.app import App
from textual_plotext import PlotextPlot

from dev_org import settings
from dev_org.commands import stats as stats_cmd
from dev_org.tui import stats as stats_tab
from dev_org.tui.stats import StatsTab

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    import pytest
    from textual.app import ComposeResult

NOW = datetime(2026, 12, 27, 12, 30, tzinfo=UTC)


def _docs() -> dict[str, bytes]:
    return {
        w: json.dumps(stats_cmd.stats_document([NOW - timedelta(hours=2)], [], now=NOW, window=w)).encode()
        + b"\n"
        for w in stats_tab.WINDOWS
    }


class _Lines:
    def __init__(self, lines: list[bytes]) -> None:
        self.lines = lines

    async def readline(self) -> bytes:
        return self.lines.pop(0) if self.lines else b""


class _Proc:
    def __init__(self, lines: list[bytes]) -> None:
        self.stdout = _Lines(lines)

    def kill(self) -> None:
        pass


class _Host(App[None]):
    def compose(self) -> ComposeResult:
        yield StatsTab()


def _spawner(started: list[tuple[object, ...]]) -> Any:
    async def spawn(*argv: object, **_kw: object) -> _Proc:
        started.append(argv)
        return _Proc(list(_docs().values()))

    return spawn


def test_w_starts_no_process_once_the_first_read_is_done(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[tuple[object, ...]] = []
    monkeypatch.setattr(asyncio, "create_subprocess_exec", _spawner(started))

    async def go() -> None:
        async with _Host().run_test(size=(120, 38)) as pilot:
            tab = pilot.app.query_one(StatsTab)
            tab.shown()
            await pilot.pause(stats_tab.READ_AFTER_S + 0.3)
            assert len(started) == 1
            assert started[0][-2:] == ("--window", "all")
            assert set(tab.docs) == set(stats_tab.WINDOWS)
            for _ in stats_tab.WINDOWS:
                await pilot.press("w")
                await pilot.pause(stats_tab.READ_AFTER_S + 0.1)
            assert len(started) == 1

    asyncio.run(go())


def test_w_draws_the_new_window_within_a_fifth_of_a_second(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[tuple[object, ...]] = []
    monkeypatch.setattr(asyncio, "create_subprocess_exec", _spawner(started))

    async def go() -> None:
        async with _Host().run_test(size=(120, 38)) as pilot:
            tab = pilot.app.query_one(StatsTab)
            tab.shown()
            await pilot.pause(stats_tab.READ_AFTER_S + 0.3)
            plot = tab.query_one("#plot", PlotextPlot)
            # The switch and the chart's own build are timed; the test pilot's
            # repaint of the whole screen is not, as it costs the same for any key.
            for want in ("48h", "7d", "24h"):
                began = time.perf_counter()
                tab.action_window()
                chart = plot.plt.build()
                took = time.perf_counter() - began
                assert stats_tab.WINDOWS[tab.window] == want
                assert stats_tab.chart_title(0, want) in chart
                assert took < 0.2, f"{want} took {took:.3f} s"

    asyncio.run(go())


def test_an_idle_tab_neither_redraws_nor_uses_the_processor(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[tuple[object, ...]] = []
    monkeypatch.setattr(asyncio, "create_subprocess_exec", _spawner(started))
    idle_s = 3.0

    async def go() -> None:
        async with _Host().run_test(size=(120, 38)) as pilot:
            tab = pilot.app.query_one(StatsTab)
            tab.shown()
            await pilot.pause(stats_tab.READ_AFTER_S + 0.3)
            draws: list[int] = []
            monkeypatch.setattr(tab, "draw", lambda: draws.append(1))
            cpu = time.process_time()
            await asyncio.sleep(idle_s)
            used = time.process_time() - cpu
            assert draws == []
            assert len(started) == 1
            assert used / idle_s < 0.02, f"{100 * used / idle_s:.2f} % of one processor"

    asyncio.run(go())


def test_the_command_reads_the_trace_once_for_every_window(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    reads: list[datetime] = []

    def read_events(_trace: Path, since: datetime) -> list[dict[str, object]]:
        reads.append(since)
        merged: dict[str, object] = {
            "event_type": "pr.merged",
            "occurred_at": (NOW - timedelta(days=5)).isoformat(),
        }
        return [merged]

    monkeypatch.setattr(stats_cmd, "read_events", read_events)
    monkeypatch.setattr(stats_cmd, "read_github", lambda _since, _now: ([], []))
    monkeypatch.setattr(stats_cmd, "configured_lanes", lambda: 3)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    got: Iterator[tuple[str, dict[str, object]]] = stats_cmd.read_stats_documents(stats_cmd.WINDOWS, now=NOW)
    docs = dict(got)
    assert len(reads) == 1
    assert list(docs) == ["24h", "48h", "7d"]
    week: Any = docs["7d"]["merges"]
    day: Any = docs["24h"]["merges"]
    assert sum(week["per_hour"]) == 1
    assert sum(day["per_hour"]) == 0
