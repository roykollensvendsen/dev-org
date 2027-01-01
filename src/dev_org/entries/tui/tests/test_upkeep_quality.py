"""The Upkeep tab's text is pinned, so its code can be rearranged without changing it (issue #2620)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from textual.app import App
from textual.widgets import DataTable, Static

from dev_org.entries.tui import upkeep
from dev_org.entries.tui.tests.complexity_door import python_adapter
from dev_org.entries.tui.upkeep import UpkeepTab, runs_text

if TYPE_CHECKING:
    from textual.app import ComposeResult

#: The most paths one function may have, as ``dev-org quality`` counts them.
LIMIT = 10


def _job(name: str, state: str, did: str, **facts: Any) -> dict[str, Any]:
    """One job of the document, with no run in the record unless ``facts`` says so."""
    plain = {"trigger": "each round", "last": "", "runs_24h": 0, "recent": []}
    return {"job": name, "state": state, "did": did, **plain, **facts}


def _run(at: str, what: str, *issues: str) -> dict[str, Any]:
    return {"at": at, "what": what, "issues": list(issues)}


SPLITS = [
    _run("19.12 11.00", "proposed 2 splits", "7", "8"),
    _run("19.12 10.00", "no issue needs a split"),
    _run("19.12 09.00", "failed: gh refused", "PR 12"),
]
#: One job of each kind: fine, failed, never seen, and one that keeps its own log and has no count.
JOBS = [
    _job(
        "Write new issues", "ok", "1 of 1 did something", trigger="< 8 ready", last="19.12 10.00", runs_24h=1
    ),
    _job(
        "Find too-big issues",
        "bad",
        "2 wait for a split, 1 unseen",
        last="19.12 11.00",
        runs_24h=3,
        recent=SPLITS,
        waiting=[7, 9],
        unseen=[9],
    ),
    _job("File quality issues", "unseen", "not recorded", trigger="measure"),
    _job("Keep the loop alive", "ok", "kept alive", last="11.59", runs_24h=None, note="its own log"),
]
WIDE = [
    ["  Write new issues", "< 8 ready", "19.12 10.00", "1", "1 of 1 did something"],
    ["● Find too-big issues", "each round", "19.12 11.00", "3", "2 wait for a split, 1 unseen"],
    ["? File quality issues", "measure", "never", "0", "not recorded"],
    ["  Keep the loop alive", "each round", "11.59", "", "kept alive"],
]
NARROW = [[job, *rest] for job, _on, *rest in WIDE]
FOOT = "write nothing to the record · Enter shows a job's last runs"


class _TabApp(App[None]):
    """Only the tab, reading a document handed to it."""

    def __init__(self, doc: dict[str, Any]) -> None:
        super().__init__()
        self.doc = doc

    async def _read(self) -> dict[str, Any]:
        return self.doc

    def compose(self) -> ComposeResult:
        yield UpkeepTab(self._read)


def _drawn(doc: dict[str, Any], width: int) -> tuple[list[str], list[list[str]], str]:
    """The headings, the rows and the line under the table, as the tab shows them after reading ``doc``."""

    async def go() -> tuple[list[str], list[list[str]], str]:
        app = _TabApp(doc)
        async with app.run_test(size=(width, 30)) as pilot:
            app.query_one(UpkeepTab).shown()
            await pilot.pause(upkeep.READ_AFTER_S + 0.1)
            await app.workers.wait_for_complete()
            await pilot.pause()
            table = app.query_one("#upkeep_t", DataTable)
            heads = [str(column.label) for column in table.columns.values()]
            rows = [[str(cell) for cell in table.get_row_at(i)] for i in range(table.row_count)]
            return heads, rows, str(app.query_one("#upkeep_note", Static).render())

    return asyncio.run(go())


@pytest.mark.parametrize(
    ("doc", "width", "heads", "rows", "note"),
    [
        (
            {},
            120,
            ["job", "on", "last", "24 h", "did"],
            [],
            f"  ● 0 failed or ran without effect · ? 0 {FOOT}",
        ),
        (
            {"jobs": JOBS},
            120,
            ["job", "on", "last", "24 h", "did"],
            WIDE,
            f"  ● 1 failed or ran without effect · ? 1 {FOOT}",
        ),
        (
            {"jobs": JOBS},
            80,
            ["job", "last", "24 h", "did"],
            NARROW,
            f"  ● 1 failed or ran without effect · ? 1 {FOOT}",
        ),
    ],
    ids=["empty", "every kind", "every kind, narrow"],
)
def test_the_tab_draws_the_same_text(
    doc: dict[str, Any], width: int, heads: list[str], rows: list[list[str]], note: str
) -> None:
    assert _drawn(doc, width) == (heads, rows, note)


@pytest.mark.parametrize(
    ("job", "text"),
    [
        (
            JOBS[1],
            (
                "Find too-big issues   on: each round\n\n"
                "2 issues are labelled to be split; the check has not named 1 of them in 24 h:\n  #9\n\n"
                "19.12 11.00  proposed 2 splits  #7 #8\n"
                "19.12 10.00  no issue needs a split\n"
                "19.12 09.00  failed: gh refused  PR 12\n"
                "\nnewest first · Esc closes"
            ),
        ),
        (
            JOBS[3],
            (
                "Keep the loop alive   on: each round\nits own log\n\n"
                "No run of this job is in dev-org's record.\n"
                "It may run, but nothing shows whether it does or what it does."
                "\nnewest first · Esc closes"
            ),
        ),
    ],
    ids=["runs", "no runs"],
)
def test_a_job_opened_from_the_tab_reads_the_same(job: dict[str, Any], text: str) -> None:
    assert runs_text(job).plain == text


def test_no_function_that_draws_the_tab_is_over_ten() -> None:
    path = Path(upkeep.__file__)
    facts = python_adapter().read(path.parents[1], path)
    steps = {function.name: function.complexity or 0 for function in facts.functions or ()}
    assert {"draw", "columns", "row", "note", "runs_text"} <= steps.keys()
    assert {name: count for name, count in steps.items() if count > LIMIT} == {}
