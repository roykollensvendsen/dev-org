"""The project's Quality tab: grades for the system, each layer and each module (issue #1668).

Built to the approved demo ``docs/design/tui-demo/quality_demo.py``, its
Summary view: a tree with the whole system at the root and its layers under
it, where Enter folds a layer's modules out, '?' explains the columns, and one
line at the bottom names the system's grade and its bottleneck.

The tab reads only the document ``dev-org quality`` already kept, through
``dev_org.core.quality.measure.latest`` (issue #1791). It never measures, so a key
never waits on a measurement.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from rich.text import Text
from textual import on
from textual.binding import Binding, BindingType
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DataTable, Static

from dev_org.core.cargo_results import is_crate_checkout
from dev_org.core.quality import deliveries as quality_deliveries
from dev_org.core.quality import delivery_effect as quality_delivery_effect
from dev_org.core.quality import groom as quality_groom
from dev_org.core.quality import history as quality_history
from dev_org.core.quality import measure as quality
from dev_org.core.quality import module_folders as quality_module_folders
from dev_org.core.quality import profile as quality_profile
from dev_org.core.quality import project_store
from dev_org.follow import module_work
from dev_org.tui import quality_head
from dev_org.tui.quality import complexity as quality_complexity
from dev_org.tui.quality import coupling as quality_coupling
from dev_org.tui.quality import coupling_trend as quality_coupling_trend
from dev_org.tui.quality import coverage as quality_coverage
from dev_org.tui.quality import effect as quality_effect
from dev_org.tui.quality import hotspots as quality_hotspots
from dev_org.tui.quality import jobs as quality_jobs
from dev_org.tui.quality import layers as quality_layers
from dev_org.tui.quality import modules as quality_modules
from dev_org.tui.quality import propagation_trend as quality_propagation
from dev_org.tui.quality import rows as quality_rows
from dev_org.tui.quality import sublevels as quality_sublevels
from dev_org.tui.quality import trend as quality_trend
from dev_org.tui.quality.table import QualityTable

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from rich.console import Group
    from textual.app import ComposeResult

#: Reading the kept document waits until the key that showed the tab is drawn (TUI-9).
READ_AFTER_S = 0.05
#: The view of the numbered layer grid (TUI-15).
LAYERS = "Layers & cycles"
#: The views drawn from the document alone, with no state of the tab: their columns and rows.
#: Each plain view's column headers, given the measured document; the trend
#: is a chart drawn beside the table, so it has none.
PLAIN_COLUMNS: dict[str, Callable[[dict[str, Any]], list[tuple[Text, int]]]] = {
    quality_hotspots.VIEW: quality_hotspots.columns,
    quality_coupling.VIEW: lambda _doc: quality_coupling.columns(),
    quality_coverage.VIEW: lambda _doc: quality_coverage.columns(),
    quality_sublevels.VIEW: lambda _doc: quality_sublevels.columns(),
    quality_trend.VIEW: lambda _doc: [],
    quality_coupling_trend.VIEW: lambda _doc: [],
}
PLAIN_ROWS: dict[str, Callable[[dict[str, Any]], list[tuple[str, list[Text]]]]] = {
    quality_hotspots.VIEW: quality_hotspots.rows,
    quality_coupling.VIEW: quality_coupling.rows,
    quality_coverage.VIEW: quality_coverage.rows,
    quality_sublevels.VIEW: quality_sublevels.rows,
    quality_trend.VIEW: lambda _doc: [],
    quality_coupling_trend.VIEW: lambda _doc: [],
}
#: The views drawn as a chart over a small table, in place of the tab's own table.
CHARTS = (quality_trend.VIEW, quality_coupling_trend.VIEW)

#: What '?' explains per view, given the document; a view not named here explains the Summary.
EXPLAINED: dict[str, Callable[[dict[str, Any]], Group | str]] = {
    LAYERS: quality_layers.notes,
    quality_sublevels.VIEW: quality_sublevels.explain,
    quality_hotspots.VIEW: lambda _doc: quality_hotspots.EXPLAIN,
    quality_coupling.VIEW: quality_coupling.explain,
    quality_trend.VIEW: lambda _doc: quality_trend.EXPLAIN,
    quality_coupling_trend.VIEW: lambda _doc: (
        f"{quality_coupling_trend.EXPLAIN}\n{quality_propagation.EXPLAIN}"
    ),
    quality_complexity.VIEW: quality_complexity.explain,
}
#: The views whose '?' dialog is titled with the view's own name, as the demo titles it.
TITLED = (quality_complexity.VIEW,)


def checkout() -> Path | None:
    """The Rust project the view was started in, else the dev-org checkout it runs from, else None."""
    if is_crate_checkout(Path.cwd()):
        return Path.cwd()
    for parent in Path(__file__).resolve().parents:
        if (parent / "src" / "dev_org").is_dir() and (parent / ".git").exists():
            return parent
    return None


def dev_orgs_own(doc: dict[str, Any]) -> bool:
    """Whether the document measures dev-org's own source, which its trace, history and board are about."""
    return quality_groom.source_root(doc) == quality_groom.PYTHON_SOURCE_ROOT


def project_document(folder: Path) -> dict[str, Any] | None:
    """The kept document of another project's checkout at ``folder``; None in dev-org's own or any other."""
    commit = quality.head_commit(folder)
    doc = quality.kept_document(quality.documents_folder(), commit) if commit else None
    # Nobody reads that project's board yet, so its work column shows a dash, not "?" for an answer to come.
    return None if doc is None or dev_orgs_own(doc) else {**doc, "work": {}}


def _latest(root: Path) -> dict[str, Any] | None:
    """The newest kept document of ``root``; a Rust project only ever gets its own (issue #3213)."""
    folder = project_store.documents_folder(root) if is_crate_checkout(root) else None
    return quality.latest(root, folder)


def _crate_history() -> bool:
    """Whether the view was started in a Rust project, whose own history is kept beside it (issue #3213)."""
    root = checkout()
    return root is not None and is_crate_checkout(root)


async def read_quality() -> dict[str, Any]:
    """The kept quality document of the checkout (issue #1791); empty when none is kept.

    Started in another project's checkout, the view shows that project's
    document, the one ``dev-org quality --record`` keeps (issue #3305). It never
    measures: it only reads what is already kept, so no key waits on a
    measurement.
    """
    other = await asyncio.to_thread(project_document, Path.cwd())
    if other is not None:
        return other
    root = checkout()
    if root is None:
        return {}
    try:
        doc = await asyncio.to_thread(_latest, root)
    except OSError, ValueError:
        return {}
    return doc if isinstance(doc, dict) else {}


def read_history() -> list[dict[str, Any]]:
    """The project's kept quality history, oldest first; empty when none is kept or it cannot be read."""
    root = checkout()
    try:
        own = root is not None and is_crate_checkout(root)
        return quality_history.read(
            project_store.history_file(root) if root and own else quality.history_file()
        )
    except OSError, ValueError:
        return []


def read_cuts() -> tuple[float, ...]:
    """The propagation grade cuts of the shown project's profile; the default ones when it has none."""
    root = checkout()
    try:
        cuts = quality_profile.load(root).cuts if root else quality_profile.CLEAN.cuts
    except OSError, ValueError:
        cuts = quality_profile.CLEAN.cuts
    return tuple(cuts.get(quality_propagation.CUTS_KEY, quality_propagation.DEFAULT_CUTS))


def folders_under(line: str | Text, doc: dict[str, Any]) -> str | Text:
    """The Summary's line with the module folders' totals under it, once they are measured (issue #5856)."""
    part = doc.get(quality_module_folders.FIELD)
    if not isinstance(part, dict):
        return line
    return Text.assemble(line, "\n", quality_module_folders.totals_line(part))


def project_name(doc: dict[str, Any]) -> str:
    """Whose numbers the tab shows (issue #5301): a Rust project by its folder, else dev-org for its own."""
    root = checkout()
    if root is not None and is_crate_checkout(root):
        return root.name
    return "dev-org" if dev_orgs_own(doc) else ""


class Explain(ModalScreen[None]):
    """What '?' opens over the tab: the columns left to right, the grades and the bottleneck."""

    DEFAULT_CSS = """
    Explain { align: center middle; }
    Explain > VerticalScroll { width: 90%; max-width: 120; height: 85%; border: round #0178d4;
                               background: $panel; padding: 0 1; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape,question_mark,q", "close", "close")]

    def __init__(self, doc: dict[str, Any], view: str = "Summary") -> None:
        """Keep the document the dialog explains, and the view it explains."""
        super().__init__()
        self.doc = doc
        self.view = view

    def compose(self) -> ComposeResult:
        """The explanation, and how to close it."""
        with VerticalScroll(id="explain"):
            named = self.view if self.view in TITLED else "what you see"
            yield Static(Text(f"Quality: {named}", style="bold"))
            yield Static(EXPLAINED.get(self.view, quality_rows.explain)(self.doc))
            yield Static(Text("↑↓ scroll · Esc or ? closes", style="dim"))

    def on_mount(self) -> None:
        """The arrows scroll the dialog."""
        self.query_one("#explain").focus()

    def action_close(self) -> None:
        """Back to the tab."""
        self.dismiss(None)


class QualityTab(Vertical, can_focus=True):
    """The grade tree and the bottleneck line, fed by the quality document."""

    DEFAULT_CSS = """
    QualityTab { height: 1fr; }
    QualityTab #quality_head { height: auto; }
    QualityTab #quality_t { height: 1fr; }
    QualityTab #quality_chart { height: 1fr; }
    QualityTab #quality_effect { height: auto; }
    QualityTab #quality_why { height: auto; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("question_mark", "explain", "explain"),
        Binding("left", "view(-1)", "previous view", priority=True, show=False),
        Binding("right", "view(1)", "next view", priority=True, show=False),
        Binding("s", "sort(1)", "sort →"),
        Binding("S", "sort(-1)", "sort ←"),
        Binding("d", "decoupling", "decoupling"),
    ]
    #: The views built so far, left to right; the arrows move between them (TUI-13).
    BUILT = (
        "Summary",
        quality_hotspots.VIEW,
        quality_coupling.VIEW,
        "Modules",
        quality_complexity.VIEW,
        LAYERS,
        quality_sublevels.VIEW,
        quality_jobs.VIEW,
        quality_coverage.VIEW,
        quality_trend.VIEW,
        quality_coupling_trend.VIEW,
    )

    def __init__(self, reader: Callable[[], Awaitable[dict[str, Any]]] | None = None, **kw: object) -> None:
        """Keep the reader that fetches the quality document."""
        super().__init__(**kw)  # type: ignore[arg-type]
        self.reader = reader or read_quality
        self.doc: dict[str, Any] = {}
        self.open_layers: frozenset[str] = frozenset()
        self.open_mods: frozenset[str] = frozenset()  # modules folded out in Responsibility
        self.keys: list[str] = []
        self.reading = False
        self.why: str | Text = ""
        self.view = "Summary"
        self.decoupled = False  # the Coupling trend draws propagation cost, not the older counts
        self.sort_on = quality_modules.SORT_ON
        self.cc_sort_on = quality_complexity.SORT_ON
        self.rested = 0  # the last grid row the cursor rested on, to tell its way
        self.grid = quality_layers.Grid()
        self.grid_of: dict[str, Any] | None = None  # the document the grid was built from

    def compose(self) -> ComposeResult:
        """A title, the tree, and the line naming the bottleneck."""
        yield Static(quality_head.head({}), id="quality_head")
        yield QualityTable(id="quality_t", cursor_type="row", zebra_stripes=True)
        yield Static("", id="quality_chart")
        yield Static("", id="quality_effect")
        yield Static("Measuring the code...", id="quality_why")

    def on_mount(self) -> None:
        """The columns, before any document arrives."""
        table = self.query_one("#quality_t", DataTable)
        for label, width in quality_rows.COLUMNS:
            table.add_column(label, width=width)
        # Hidden until its rows arrive: an empty table still draws every line of its height,
        # which kept the key that shows the tab near 0.2 s on a loaded machine.
        table.display = False
        self.query_one("#quality_chart", Static).display = False
        self.query_one("#quality_effect", Static).display = False

    def draw_effect(self) -> None:
        """Under the Summary, what decoupling did for deliveries; hidden on the other views and until read."""
        shown = quality_effect.table(self.doc) if self.view == "Summary" else None
        box = self.query_one("#quality_effect", Static)
        if shown is not None:
            box.update(shown)
        if box.display != (shown is not None):
            box.display = shown is not None

    def draw_chart(self) -> bool:
        """On a trend, hide the table and draw the chart with its small table; False on any other view."""
        chart = self.query_one("#quality_chart", Static)
        chart.display = self.view in CHARTS
        if not chart.display:
            return False
        self.query_one("#quality_t", DataTable).display = False
        width, height = max(self.size.width, 40), self.size.height
        if self.view == quality_trend.VIEW:
            chart.update(quality_trend.body(self.doc, width - 2, max(height - 12, 10)))
        else:
            under = Text.from_markup(quality_rows.bottleneck(self.doc)).cell_len
            room = height - quality_head.LINES - 1 - under // width
            draw = quality_propagation.body if self.decoupled else quality_coupling_trend.body
            chart.update(draw(self.doc, width, room))
        return True

    def shown(self) -> None:
        """The tab came into view: focus the tree, and read the document once, in the background."""
        table = self.query_one("#quality_t", DataTable)
        if table.display:
            table.focus()
        else:
            self.focus()  # the tree takes the focus over when its rows arrive
        if self.doc or self.reading:
            return
        self.reading = True
        self.set_timer(READ_AFTER_S, lambda: self.run_worker(self._load(), group="quality", exclusive=True))

    async def _load(self) -> None:
        doc = await self.reader()
        # dev-org's trace, history and board say nothing about another project's modules.
        own = bool(doc) and self.reader is read_quality and dev_orgs_own(doc)
        if own:
            doc["deliveries"] = await asyncio.to_thread(quality_deliveries.recent)
        if own or (bool(doc) and self.reader is read_quality and _crate_history()):
            doc["history"] = await asyncio.to_thread(read_history)
            doc["history_first"] = quality_hotspots.first_day(doc["history"])
            doc["propagation_cuts"] = await asyncio.to_thread(read_cuts)
            doc["project"] = await asyncio.to_thread(project_name, doc)
        self.reading = False
        self.doc = doc
        self.draw_head()
        self.draw()
        if own:
            # Side by side: the trace takes some 19 s to read, and Hotspots must not wait on it.
            await asyncio.gather(self._load_effect(doc), self._load_work(doc), self._load_folders(doc))

    async def _load_effect(self, doc: dict[str, Any]) -> None:
        """What decoupling did for deliveries, read from the trace after the grades are drawn."""
        doc["delivery_effect"] = await asyncio.to_thread(quality_delivery_effect.recent)
        self.draw_effect()

    async def _load_folders(self, doc: dict[str, Any]) -> None:
        """What each module's folder holds, measured from the checkout when the kept document lacks it."""
        root = checkout()
        if quality_module_folders.FIELD not in doc and root is not None:
            doc[quality_module_folders.FIELD] = await asyncio.to_thread(quality_module_folders.measure, root)
        self.draw_why()

    async def _load_work(self, doc: dict[str, Any]) -> None:
        """Who works on each module, read last: GitHub takes seconds, and the grades must not wait."""
        doc["work"] = await asyncio.to_thread(module_work.read)
        if self.view == quality_hotspots.VIEW:
            self.draw()

    def draw_head(self) -> None:
        """The line of views with the chosen one marked, and the chosen view's title."""
        titles = {
            "Modules": quality_modules.title(self.doc),
            LAYERS: quality_layers.TITLE,
            quality_sublevels.VIEW: quality_sublevels.title(self.doc),
            quality_hotspots.VIEW: quality_hotspots.TITLE,
            quality_coupling.VIEW: quality_coupling.title(self.doc),
            quality_jobs.VIEW: quality_jobs.title(self.doc),
            quality_coverage.VIEW: quality_coverage.title(self.doc),
            quality_trend.VIEW: quality_trend.TITLE,
            quality_coupling_trend.VIEW: quality_coupling_trend.TITLE,
            quality_complexity.VIEW: quality_complexity.title(self.doc),
        }
        text = titles.get(self.view, quality_head.TITLE)
        width = self.size.width
        self.query_one("#quality_head", Static).update(quality_head.head(self.doc, self.view, text, width))

    def on_resize(self) -> None:
        """A new width scrolls the line of views again, so the chosen one stays in sight (issue #3181)."""
        self.draw_head()

    def action_view(self, by: int) -> None:
        """Left and right move to the previous or next view built so far."""
        self.view = self.BUILT[(self.BUILT.index(self.view) + by) % len(self.BUILT)]
        table = self.query_one("#quality_t", DataTable)
        table.clear(columns=True)
        # The grid's cells touch, so its lines join; the other views keep a space each side.
        table.cell_padding = 0 if self.view == LAYERS else 1
        for label, width in self.view_columns():
            table.add_column(label, width=width)
        self.keys = []
        self.draw_head()
        self.draw_effect()
        self.draw()
        self.refresh_bindings()  # the footer offers 'd' only on the Coupling trend

    def action_sort(self, by: int) -> None:
        """'s' sorts Modules on the next column, 'S' on the previous; the cursor stays on its module."""
        if self.view == quality_complexity.VIEW:
            self.cc_sort_on = quality_complexity.step(self.cc_sort_on, by)
            table = self.query_one("#quality_t", DataTable)
            for index, column in enumerate(table.columns.values()):
                column.label = quality_complexity.header(index, self.cc_sort_on)
            self.draw()
            return
        if self.view != "Modules":
            return
        self.sort_on = quality_modules.step(self.sort_on, by)
        table = self.query_one("#quality_t", DataTable)
        for index, column in enumerate(table.columns.values()):
            column.label = quality_modules.header(index, self.sort_on)
        self.draw()

    def view_columns(self) -> list[tuple[Text | str, int]]:
        """The chosen view's column headers and widths."""
        if self.view == "Modules":
            return [
                (quality_modules.header(i, self.sort_on), w)
                for i, (_, w, _) in enumerate(quality_modules.COLUMNS)
            ]
        if self.view == quality_jobs.VIEW:
            return list(quality_jobs.columns())
        if self.view == quality_complexity.VIEW:
            return list(quality_complexity.columns(self.cc_sort_on))
        if self.view in PLAIN_COLUMNS:
            return list(PLAIN_COLUMNS[self.view](self.doc))
        if self.view == LAYERS:
            # The labels fill their columns; right-aligning one drops its last blank (issue #3113).
            return [(Text(label), width) for label, width in self.layer_grid().columns]
        return list(quality_rows.COLUMNS)

    def view_rows(self) -> list[tuple[str, list[Any]]]:
        """The chosen view's rows: the modules sorted, the layer grid, or the tree of layers."""
        if self.view == "Modules":
            return list(quality_modules.rows(self.doc, self.sort_on))
        if self.view == quality_jobs.VIEW:
            return list(quality_jobs.rows(self.doc, self.open_mods))
        if self.view == quality_complexity.VIEW:
            return quality_complexity.rows(self.doc, self.cc_sort_on)
        if self.view in PLAIN_ROWS:
            return list(PLAIN_ROWS[self.view](self.doc))
        if self.view == LAYERS:
            return self.layer_grid().rows
        return list(quality_rows.tree(self.doc, self.open_layers))

    @on(DataTable.RowHighlighted, "#quality_t")
    def _rest(self, event: DataTable.RowHighlighted) -> None:
        """The cursor steps over the grid's header row and its lines, the way it was moving."""
        if self.view != LAYERS or not self.keys:
            return
        table = self.query_one("#quality_t", DataTable)
        here = event.cursor_row
        if 0 <= here < len(self.keys) and quality_layers.resting(self.keys[here]):
            self.rested = here
            return
        ahead = 1 if here >= self.rested else -1
        for by in (ahead, -ahead):
            spot = here
            while 0 <= spot < len(self.keys) and not quality_layers.resting(self.keys[spot]):
                spot += by
            if 0 <= spot < len(self.keys):
                self.rested = spot
                table.move_cursor(row=spot)
                return

    def place_cursor(self, table: DataTable[Any], here: str) -> None:
        """Keep the cursor on the row it was on; on the grid, else on its first layer."""
        if here in self.keys:
            table.move_cursor(row=self.keys.index(here))
        elif self.view == LAYERS:
            first = next((i for i, key in enumerate(self.keys) if quality_layers.resting(key)), 0)
            self.rested = first
            table.move_cursor(row=first)

    def layer_grid(self) -> quality_layers.Grid:
        """The layer grid of the document shown, built once per document."""
        if self.grid_of is not self.doc:
            self.grid, self.grid_of = quality_layers.grid(self.doc), self.doc
        return self.grid

    def draw(self) -> None:
        """Draw the view's rows from the document, keeping the cursor on the row it was on."""
        table = self.query_one("#quality_t", DataTable)
        here = self.keys[table.cursor_row] if 0 <= table.cursor_row < len(self.keys) else "system"
        rows = self.view_rows()
        table.clear()
        for key, cells in rows:
            table.add_row(*cells, key=key)
        self.keys = [key for key, _ in rows]
        self.place_cursor(table, here)
        if self.draw_chart():
            if table.has_focus:
                self.focus()
        elif rows and not table.display:
            # An empty document has no rows: showing the table would only lay out
            # and draw its empty lines, which put the Tab onto the tab near 0.2 s.
            table.display = True
            if self.has_focus:
                table.focus()
        self.draw_why()

    def draw_why(self) -> None:
        """The line under the view, updated only when it changed."""
        why = self.why_line()
        if why != self.why:
            # Folding a layer keeps the line; updating it anyway costs a layout pass per Enter.
            self.why = why
            self.query_one("#quality_why", Static).update(why)

    def why_line(self) -> str | Text:
        """The line under the view: the ratchet's state, or the system's bottleneck."""
        if self.view == quality_trend.VIEW and self.doc:
            return quality_trend.ratchet(self.doc)
        line = (
            quality_rows.bottleneck(self.doc)
            or "No quality document kept yet: run dev-org quality --record in its checkout."
        )
        return folders_under(line, self.doc) if self.view == "Summary" else line

    @on(DataTable.RowSelected, "#quality_t")
    def _fold(self, event: DataTable.RowSelected) -> None:
        """Enter on a layer or a module folds it out or in; nothing on this tab opens a screen."""
        event.stop()
        if self.view == quality_jobs.VIEW:
            key = str(event.row_key.value or "")
            self.open_mods = quality_jobs.fold(self.open_mods, key)
            self.keys[event.cursor_row] = key.split("/", maxsplit=1)[
                0
            ]  # the cursor stays on the module it folded
            self.draw()
            return
        if self.view != "Summary":
            return
        layer = str(event.row_key.value or "").split("/")[0]
        if not layer or layer == "system":
            return
        self.open_layers = self.open_layers ^ {layer}
        table = self.query_one("#quality_t", DataTable)
        self.keys[table.cursor_row] = layer  # the cursor stays on the layer it folded
        self.draw()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """``d decoupling`` is offered only on the Coupling trend, the one view it changes (issue #5214)."""
        if action == "decoupling":
            return self.view == quality_coupling_trend.VIEW
        return super().check_action(action, parameters)

    def action_decoupling(self) -> None:
        """'d' switches the Coupling trend between the older counts and propagation cost (issue #5214)."""
        self.decoupled = not self.decoupled
        self.draw_chart()

    def action_explain(self) -> None:
        """'?' explains the columns, left to right, and where the system stands."""
        self.app.push_screen(Explain(self.doc, self.view))
