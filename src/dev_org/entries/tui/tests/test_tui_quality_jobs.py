"""The Quality tab's Responsibility view lists modules by extra jobs and folds them out (issue #1701)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest
from textual.widgets import DataTable

from dev_org.entries.tui import screens
from dev_org.entries.tui.quality import jobs as quality_jobs
from dev_org.entries.tui.quality.screen import QualityTab
from dev_org.entries.tui.tests.key_rounds import best_of_rounds
from dev_org.entries.tui.tests.test_tui_quality_modules import DOC, LIMIT
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import World


def to_view(view: str) -> tuple[str, ...]:
    """The arrow presses from the Summary to a view, counted from the tab's own order of views.

    A count written by hand lands on the wrong view as soon as a new one is put in front of it
    (PR #3177 put Sub-levels before Responsibility, and these tests then saw Sub-levels).
    """
    return ("right",) * QualityTab.BUILT.index(view)


#: From the Summary to the Responsibility view.
TO_JOBS = to_view(quality_jobs.VIEW)


async def _open(view: Any, pilot: Any) -> None:
    await view.push_screen(screens.ProjectScreen("shop"))
    await pilot.pause()
    for _ in range(5):
        await pilot.press("tab")
    await pilot.pause(0.4)


def _extra(table: DataTable[Any]) -> list[int]:
    return [int(table.get_row_at(i)[3].plain.replace(quality_jobs.NONE, "0")) for i in range(table.row_count)]


def test_the_responsibility_view_folds_a_module_into_its_groups() -> None:
    worst = max(DOC["modules"], key=lambda m: (m["extra_jobs"], m["lines"]))

    async def run() -> None:
        async def reader() -> dict[str, Any]:
            return DOC

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(160, 40)) as pilot:
            await _open(view, pilot)
            tab = view.screen.query_one(QualityTab)
            await pilot.press(*TO_JOBS)
            await pilot.pause()
            table = view.screen.query_one("#quality_t", DataTable)
            assert tab.view == quality_jobs.VIEW
            assert "Jobs per module" in str(view.screen.query_one("#quality_head").render())
            labels = [column.label.plain for column in table.columns.values()]
            assert labels[3:7] == ["▼extra", "jobs", "reasons", "in file"]
            # Every module once, worst first.
            assert sorted(tab.keys) == sorted(m["module"] for m in DOC["modules"])
            assert _extra(table) == sorted(_extra(table), reverse=True)
            assert tab.keys[0] == worst["module"]
            # Enter folds the worst module out into its groups, coloured by sign.
            await pilot.press("enter")
            await pilot.pause()
            groups = [k for k in tab.keys if k.startswith(worst["module"] + "/")]
            assert len(groups) == len(worst["part_files"]) + len(worst["reason_files"])
            first = table.get_row_at(1)[0]
            assert first.plain.strip() == "imports 1"
            assert str(first.style) == quality_jobs.IMPORTS
            changes = table.get_row_at(1 + len(worst["part_files"]))[0]
            assert changes.plain.strip() == "changes 1"
            assert str(changes.style) == quality_jobs.CHANGES
            assert table.get_row_at(0)[0].plain.startswith("▾ ")
            # Enter again folds it back in, and the cursor stays on it.
            await pilot.press("enter")
            await pilot.pause()
            assert len(tab.keys) == len(DOC["modules"])
            assert table.cursor_row == 0

    asyncio.run(run())


def test_a_job_sentence_with_an_and_is_marked() -> None:
    mixed = {
        "module": "core.generation.switch.activation",
        "layer": "core",
        "lines": 900,
        "extra_jobs": 2,
        "parts": 3,
        "reasons": 1,
        "file_jobs": 0,
        "stated": True,
        "mixed_words": ["and"],
        "sentence": "Controlled activation, rollback, and blue/green upgrade.",
        "part_files": [],
        "reason_files": [],
        "big_files": [
            {
                "file": "core/generation/switch/activation.py",
                "job_groups": [{"lines": 120, "names": ["roll", "swap"]}],
            }
        ],
    }
    cells = quality_jobs.cells(mixed)
    assert [c.plain for c in cells[3:8]] == ["2", "3", "1", quality_jobs.NONE, "◐"]
    assert str(cells[3].style) == "bold red"
    marked = [span for span in cells[8].spans if str(span.style) == "bold yellow"]
    assert [cells[8].plain[s.start : s.end] for s in marked] == ["and"]
    plain = quality_jobs.cells({**mixed, "mixed_words": []})
    assert plain[7].plain == "●"
    unsaid = quality_jobs.cells({**mixed, "stated": False, "sentence": ""})
    assert unsaid[7].plain == quality_jobs.NONE
    assert unsaid[8].plain == "not written down"
    # A large file's groups fold out in the file's colour, with their lines.
    ((key, row),) = quality_jobs.groups(mixed)
    assert key.startswith("core.generation.switch.activation/f")
    assert str(row[0].style) == quality_jobs.IN_FILE
    assert row[2].plain == "120"
    assert quality_jobs.fold(frozenset({"a"}), "a/p0") == frozenset()


@pytest.mark.speed
def test_switching_to_the_responsibility_view_and_moving_its_rows_stays_inside_a_tenth_of_a_second() -> None:
    keys = [*TO_JOBS, "down", "down", "enter", "down", "enter", "end", "home", "left", "right"]

    async def run() -> list[float]:
        took: list[float] = []

        async def reader() -> dict[str, Any]:
            return DOC

        view: Any = DevOrgTop(World())
        view.quality_reader = reader
        async with view.run_test(size=(160, 40)) as pilot:
            view.speed = 0
            await _open(view, pilot)
            for key in keys:
                cpu = time.process_time()
                await pilot.press(key)
                await pilot.pause()
                took.append(time.process_time() - cpu)
            assert view.screen.query_one(QualityTab).view == quality_jobs.VIEW
        return took

    best = best_of_rounds(run, LIMIT)
    slow = {f"{i}:{keys[i]}": round(t, 3) for i, t in enumerate(best) if t >= LIMIT}
    assert not slow, f"keys over {LIMIT} s: {slow}"
