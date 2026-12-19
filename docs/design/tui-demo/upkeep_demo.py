# /// script
# requires-python = ">=3.12"
# dependencies = ["textual>=8"]
# ///
"""dev-org top, Upkeep tab: a demo on dev-org's real record.

A prototype for the owner to try before anything is built. dev-org has jobs
that run on their own, on a time or on an event: refilling the backlog,
proposing splits, watching main, sweeping red pull requests, measuring
quality after a merge. They only showed when something had stopped. This tab
lists them, one row each: what starts it, when it last ran, how often in the
last 24 hours, and what it achieved. A row turns red when the job failed, or
ran 20 times or more without achieving anything. A job that writes nothing
to dev-org's record says "not recorded". Enter opens a job's last runs.

Run:  uv run docs/design/tui-demo/upkeep_demo.py
Data: python docs/design/tui-demo/upkeep_build.py <follow.jsonl> <night-watch.log> upkeep.json
Keys: Enter a job's last runs, Esc back, Tab project tabs, q quit.

This prototype is kept as written and is not held to the repository's lint.
"""

from __future__ import annotations

import json
from pathlib import Path

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, Footer, Static, TabbedContent, TabPane

DATA = Path(__file__).with_name("upkeep.json")
BLUE, RED, GREEN, AMBER, CYAN, GREY = "#58a6ff", "#ff7b72", "#3fb950", "#d29922", "#39c5cf", "grey62"
TABS = ["now", "board", "flow", "history", "stats", "upkeep", "where", "settings"]


def load() -> dict:
    return json.loads(DATA.read_text()) if DATA.exists() else {"read_at": "", "jobs": []}


def fill(table: DataTable, cols: list[tuple[str, int | None]], rows: list[tuple[str, list]]) -> None:
    """Rebuild a table; its columns are rebuilt when a name or a width changes."""
    keep = table.cursor_row if table.row_count else 0
    if getattr(table, "_cols", None) != tuple(cols):
        table.clear(columns=True)
        for name, width in cols:
            table.add_column(name, width=width)
        table._cols = tuple(cols)
    else:
        table.clear()
    for key, cells in rows:
        table.add_row(*cells, key=key)
    if rows:
        table.move_cursor(row=min(keep, len(rows) - 1))


class Runs(ModalScreen):
    """A job's last runs: when, what each did, and which issues it touched."""

    BINDINGS = [Binding("escape,enter,q", "close", "close")]

    def __init__(self, job: dict) -> None:
        super().__init__()
        self.job = job

    def compose(self) -> ComposeResult:
        j = self.job
        t = Text()
        t.append(j["job"], style=f"bold {CYAN}")
        t.append(f"   starts on: {j['trigger']}\n", style="grey70")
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
            bad = r["what"].startswith("failed")
            idle = r["what"].startswith(("no issue", "nothing", "skipped"))
            t.append(f"{r['at']:>11}  ", style="grey70")
            t.append(r["what"], style=RED if bad else "grey50" if idle else "grey85")
            if r["issues"]:
                t.append("  " + " ".join(x if x.startswith("PR") else f"#{x}" for x in r["issues"][:6]), style=CYAN)
            t.append("\n")
        t.append("\nnewest first · Esc closes", style="grey50")
        with Vertical(id="dlg"):
            yield Static(t)

    def action_close(self) -> None:
        self.app.pop_screen()


class UpkeepDemo(App):
    TITLE = "dev-org top"
    CSS = """
    TabbedContent { height: 1fr; }
    TabPane { padding: 0; }
    DataTable { height: auto; max-height: 100%; margin: 0 1; border: round #30363d; }
    DataTable:focus { border: round #58a6ff; }
    DataTable > .datatable--cursor { background: #1f3a5f; }
    #note { padding: 0 2; }
    ModalScreen { align: center middle; }
    #dlg { width: 100; max-width: 100%; height: auto; max-height: 100%; border: round #bc8cff; background: #161b22; padding: 1 2; }
    """
    BINDINGS = [
        Binding("tab", "next_tab", "next tab", priority=True),
        Binding("shift+tab", "next_tab(-1)", "previous tab", priority=True, show=False),
        Binding("r", "reload", "read again"),
        Binding("q", "quit", "quit"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.data = load()

    def compose(self) -> ComposeResult:
        yield Static(f" [b]dev-org[/b] ▸ project [b]dev-org[/b]   [dim]read {self.data['read_at']} · Enter a job's runs · Tab tabs[/dim]")
        with TabbedContent(initial="upkeep"):
            for name in ("Now", "Board", "Flow", "History", "Stats", "Upkeep", "Where", "Settings"):
                with TabPane(name, id=name.lower()):
                    if name == "Upkeep":
                        yield DataTable(id="jobs", cursor_type="row")
                        yield Static(id="note")
                    else:
                        yield Static(f"\n  {name}: as in the main demo (docs/design/tui-demo/demo.py).")
        yield Footer()

    def on_mount(self) -> None:
        self.draw()
        self.query_one("#jobs", DataTable).focus()

    def on_resize(self, event) -> None:
        self.draw(event.size.width)

    def draw(self, width: int | None = None) -> None:
        w = width or self.size.width or 120
        wide = w >= 100
        jobs_in = self.data["jobs"]
        # Every column is as wide as its longest text (owner, 19 Dec); "did" takes what is left.
        def fit(header: str, texts) -> int:
            return max([len(header)] + [len(t) for t in texts]) + 1
        job_w = fit("job", (j["job"] for j in jobs_in)) + 2
        start_w = fit("starts on", (j["trigger"] for j in jobs_in))
        last_w = fit("last", (j["last"] or "never" for j in jobs_in))
        runs_w = fit("24 h", ("" if j["runs_24h"] is None else str(j["runs_24h"]) for j in jobs_in))
        next_w = fit("next", (j["next"] for j in jobs_in if j["state"] != "unseen"))
        did_full = fit("did", (j["did"] for j in jobs_in))
        # "did" is what the owner reads; when space is short, "next" goes first, then "starts on".
        base = job_w + last_w + runs_w + 16
        show_next = w - base - start_w - next_w - 2 * 6 >= did_full
        show_start = show_next or w - base - start_w - 2 * 5 >= did_full
        n_cols = 4 + show_start + show_next
        did_w = max(16, min(did_full, w - (base - 16) - (start_w if show_start else 0)
                            - (next_w if show_next else 0) - 2 * n_cols - 6))
        cols = [("job", job_w)] + ([("starts on", start_w)] if show_start else []) + [
            ("last", last_w), ("24 h", runs_w), ("did", did_w)] + ([("next", next_w)] if show_next else [])
        wide = show_start
        self._show_next = show_next
        rows = []
        for i, j in enumerate(self.data["jobs"]):
            colour = {"bad": RED, "unseen": AMBER}.get(j["state"], "grey85")
            mark = {"bad": "● ", "unseen": "? "}.get(j["state"], "  ")
            cells = [Text(mark, style=colour) + Text(j["job"], style=f"bold {colour}" if j["state"] != "ok" else "grey85")]
            if wide:
                cells.append(Text(j["trigger"], style="grey62"))
            cells += [Text(j["last"] or "never", style="grey70" if j["last"] else AMBER),
                      Text("" if j["runs_24h"] is None else str(j["runs_24h"]), style="grey70", justify="right"),
                      Text(j["did"], style=colour if j["state"] != "ok" else "grey85")]
            if self._show_next:
                cells.append(Text(j["next"] if j["state"] != "unseen" else "", style="grey50"))
            rows.append((str(i), cells))
        fill(self.query_one("#jobs", DataTable), cols, rows)
        jobs = self.data["jobs"]
        bad = sum(1 for j in jobs if j["state"] == "bad")
        unseen = sum(1 for j in jobs if j["state"] == "unseen")
        note = Text("  ")
        note.append(f"● {bad} failed or ran without effect", style=RED if bad else "grey50")
        note.append(" · ", style="grey50")
        note.append(f"? {unseen} write nothing to the record", style=AMBER if unseen else "grey50")
        note.append(" · Enter shows a job's last runs", style="grey50")
        self.query_one("#note", Static).update(note)

    def on_data_table_row_selected(self, ev: DataTable.RowSelected) -> None:
        self.push_screen(Runs(self.data["jobs"][int(ev.row_key.value)]))

    def action_next_tab(self, step: int = 1) -> None:
        tabs = self.query_one(TabbedContent)
        tabs.active = TABS[(TABS.index(tabs.active) + step) % len(TABS)]

    def action_reload(self) -> None:
        self.data = load()
        self.draw()


if __name__ == "__main__":
    UpkeepDemo().run()
