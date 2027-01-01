"""The project's Upkeep tab: the jobs dev-org runs on its own (issue #1839).

Built to the approved demo ``docs/design/tui-demo/upkeep_demo.py``: one row
per job, with what starts it, when it last ran, how often in 24 hours and what
it achieved. A red row failed or ran without effect, an amber '?' row wrote
nothing to the record in 24 hours, and Enter opens a job's last runs.

The rows come from the document ``python -m dev_org.entries.cli.upkeep`` prints,
read in its own process when the tab is first shown, so no key waits on it.
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import TYPE_CHECKING, Any, ClassVar

from rich.text import Text
from textual import on
from textual.binding import Binding, BindingType
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, Static

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable

    from textual.app import ComposeResult

RED, AMBER, CYAN = "#ff7b72", "#d29922", "#39c5cf"
READ_AFTER_S = 0.05
Cols = list[tuple[str, int]]


async def read_upkeep() -> dict[str, Any]:
    """The Upkeep document of this machine; empty when it cannot be read.

    The document is built in its own process, so reading the trace never holds
    the view's interpreter and a key stays quick while it reads.
    """
    argv = [sys.executable, "-m", "dev_org.entries.cli.upkeep"]
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=120)
        doc = json.loads(out)
    except OSError, ValueError, TimeoutError:
        return {}
    return doc if isinstance(doc, dict) else {}


def _fit(header: str, texts: Iterable[str]) -> int:
    return max([len(header)] + [len(t) for t in texts]) + 1


def columns(jobs: list[dict[str, Any]], w: int) -> Cols:
    """The demo's columns: each as wide as its longest text; "on" goes first when space is short."""
    job_w = _fit("job", (j["job"] for j in jobs)) + 2
    start_w = _fit("on", (j["trigger"] for j in jobs))
    last_w = _fit("last", (j["last"] or "never" for j in jobs))
    runs_w = _fit("24 h", ("" if j["runs_24h"] is None else str(j["runs_24h"]) for j in jobs))
    did_full = _fit("did", (j["did"] for j in jobs))
    base = job_w + last_w + runs_w + 16
    show_start = w - base - start_w - 2 * 5 >= did_full
    n_cols = 4 + show_start
    did_w = max(16, min(did_full, w - (base - 16) - (start_w if show_start else 0) - 2 * n_cols - 6))
    start = [("on", start_w)] if show_start else []
    return [("job", job_w), *start, ("last", last_w), ("24 h", runs_w), ("did", did_w)]


def row(j: dict[str, Any], *, wide: bool) -> list[Text]:
    """One job's cells, coloured by its state."""
    colour = {"bad": RED, "unseen": AMBER}.get(j["state"], "grey85")
    mark = {"bad": "● ", "unseen": "? "}.get(j["state"], "  ")
    ok = j["state"] == "ok"
    cells = [Text(mark, style=colour) + Text(j["job"], style="grey85" if ok else f"bold {colour}")]
    if wide:
        cells.append(Text(j["trigger"], style="grey62"))
    runs = "" if j["runs_24h"] is None else str(j["runs_24h"])
    return [
        *cells,
        Text(j["last"] or "never", style="grey70" if j["last"] else AMBER),
        Text(runs, style="grey70", justify="right"),
        Text(j["did"], style="grey85" if ok else colour),
    ]


def note(jobs: list[dict[str, Any]]) -> Text:
    """The line under the table: how many failed and how many write nothing."""
    bad = sum(1 for j in jobs if j["state"] == "bad")
    unseen = sum(1 for j in jobs if j["state"] == "unseen")
    t = Text("  ")
    t.append(f"● {bad} failed or ran without effect", style=RED if bad else "grey50")
    t.append(" · ", style="grey50")
    t.append(f"? {unseen} write nothing to the record", style=AMBER if unseen else "grey50")
    t.append(" · Enter shows a job's last runs", style="grey50")
    return t


def runs_text(j: dict[str, Any]) -> Text:
    """A job's last runs, newest first: when, what each did, and the issues it touched."""
    t = Text()
    t.append(j["job"], style=f"bold {CYAN}")
    t.append(f"   on: {j['trigger']}\n", style="grey70")
    if j.get("note"):
        t.append(f"{j['note']}\n", style="grey50")
    t.append("\n")
    if j.get("unseen"):
        t.append(f"{len(j['waiting'])} issues are labelled to be split; the check has not named ", style=RED)
        t.append(f"{len(j['unseen'])} of them in 24 h:\n", style=RED)
        t.append("  " + " ".join(f"#{n}" for n in j["unseen"]) + "\n\n", style=CYAN)
    if not j["recent"]:
        t.append("No run of this job is in dev-org's record.\n", style=AMBER)
        t.append("It may run, but nothing shows whether it does or what it does.", style="grey70")
    for r in j["recent"]:
        t.append_text(run_line(r))
    t.append("\nnewest first · Esc closes", style="grey50")
    return t


def run_line(r: dict[str, Any]) -> Text:
    """One run: when, what it did, red when it failed, and the issues it touched."""
    bad = r["what"].startswith("failed")
    idle = r["what"].startswith(("no issue", "nothing", "skipped"))
    t = Text(f"{r['at']:>11}  ", style="grey70")
    t.append(r["what"], style=RED if bad else "grey50" if idle else "grey85")
    if r["issues"]:
        t.append("  " + " ".join(x if x.startswith("PR") else f"#{x}" for x in r["issues"][:6]), style=CYAN)
    t.append("\n")
    return t


class Runs(ModalScreen[None]):
    """A job's last runs, over the tab."""

    DEFAULT_CSS = """
    Runs { align: center middle; }
    Runs > Vertical { width: 100; max-width: 100%; height: auto; max-height: 100%;
                      border: round #bc8cff; background: $panel; padding: 1 2; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape,enter,q", "close", "close")]

    def __init__(self, job: dict[str, Any]) -> None:
        """Keep the job whose runs are shown."""
        super().__init__()
        self.job = job

    def compose(self) -> ComposeResult:
        """The runs, newest first."""
        with Vertical():
            yield Static(runs_text(self.job), id="upkeep_runs")

    def action_close(self) -> None:
        """Back to the tab."""
        self.dismiss(None)


class UpkeepTab(Vertical, can_focus=True):
    """The table of upkeep jobs and the line under it."""

    DEFAULT_CSS = """
    UpkeepTab { height: 1fr; }
    UpkeepTab #upkeep_t { height: auto; max-height: 1fr; }
    UpkeepTab #upkeep_note { height: auto; }
    """

    def __init__(self, reader: Callable[[], Awaitable[dict[str, Any]]] | None = None, **kw: object) -> None:
        """Keep the reader that builds the Upkeep document."""
        super().__init__(**kw)  # type: ignore[arg-type]
        self.reader = reader or read_upkeep
        self.doc: dict[str, Any] = {}
        self.reading = False
        self.cols: Cols = []

    def compose(self) -> ComposeResult:
        """The table and its note."""
        yield DataTable(id="upkeep_t", cursor_type="row")
        yield Static("Reading dev-org's record...", id="upkeep_note")

    def shown(self) -> None:
        """The tab came into view: focus the table, and read the record once, in the background."""
        self.query_one("#upkeep_t", DataTable).focus()
        if self.doc or self.reading:
            return
        self.reading = True
        self.set_timer(READ_AFTER_S, lambda: self.run_worker(self._load(), group="upkeep", exclusive=True))

    async def _load(self) -> None:
        self.doc = await self.reader()
        self.reading = False
        self.draw()

    def on_resize(self) -> None:
        """A new width may show or hide the "on" column."""
        if self.doc:
            self.draw()

    def draw(self) -> None:
        """Fill the table at the tab's width; the columns are rebuilt only when they change."""
        jobs = self.doc.get("jobs", [])
        table = self.query_one("#upkeep_t", DataTable)
        cols = columns(jobs, self.app.size.width or 120)  # the demo lays out by the screen's width
        keep = table.cursor_row if table.row_count else 0
        if cols != self.cols:
            table.clear(columns=True)
            for name, width in cols:
                table.add_column(name, width=width)
            self.cols = cols
        else:
            table.clear()
        for i, j in enumerate(jobs):
            table.add_row(*row(j, wide=any(name == "on" for name, _ in cols)), key=str(i))
        if jobs:
            table.move_cursor(row=min(keep, len(jobs) - 1))
        self.query_one("#upkeep_note", Static).update(note(jobs))

    @on(DataTable.RowSelected, "#upkeep_t")
    def _open(self, event: DataTable.RowSelected) -> None:
        """Enter on a job opens its last runs."""
        event.stop()
        jobs = self.doc.get("jobs", [])
        i = int(str(event.row_key.value))
        if 0 <= i < len(jobs):
            self.app.push_screen(Runs(jobs[i]))
