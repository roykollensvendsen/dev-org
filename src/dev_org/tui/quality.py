"""The project's Quality tab: grades for the system, each layer and each module (issue #1668).

Built to the approved demo ``docs/design/tui-demo/quality_demo.py``, its
Summary view: a tree with the whole system at the root and its layers under
it, where Enter folds a layer's modules out, '?' explains the columns, and one
line at the bottom names the system's grade and its bottleneck.

The tab reads only the document ``dev-org quality`` already kept, through
``dev_org.core.quality.latest`` (issue #1791). It never measures, so a key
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

from dev_org.core import quality
from dev_org.tui import quality_head, quality_layers, quality_rows
from dev_org.tui.quality_table import QualityTable

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable

    from textual.app import ComposeResult

#: Reading the kept document waits until the key that showed the tab is drawn (TUI-9).
READ_AFTER_S = 0.05


def checkout() -> Path | None:
    """The dev-org checkout this view runs from, or None when it is installed elsewhere."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "src" / "dev_org").is_dir() and (parent / ".git").exists():
            return parent
    return None


async def read_quality() -> dict[str, Any]:
    """The kept quality document of the checkout (issue #1791); empty when none is kept.

    It never measures: ``quality.latest`` only reads what ``dev-org quality``
    already kept, so no key waits on a measurement.
    """
    root = checkout()
    if root is None:
        return {}
    try:
        doc = await asyncio.to_thread(quality.latest, root)
    except OSError, ValueError:
        return {}
    return doc if isinstance(doc, dict) else {}


class Explain(ModalScreen[None]):
    """What '?' opens over the tab: the columns left to right, the grades and the bottleneck."""

    DEFAULT_CSS = """
    Explain { align: center middle; }
    Explain > VerticalScroll { width: 90%; max-width: 120; height: 85%; border: round #0178d4;
                               background: $panel; padding: 0 1; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape,question_mark,q", "close", "close")]

    def __init__(self, doc: dict[str, Any], body: Text | None = None) -> None:
        """Keep the document the dialog explains, or the view's own explanation."""
        super().__init__()
        self.doc = doc
        self.body = body

    def compose(self) -> ComposeResult:
        """The explanation, and how to close it."""
        with VerticalScroll(id="explain"):
            yield Static(Text("Quality: what you see", style="bold"))
            yield Static(self.body if self.body is not None else quality_rows.explain(self.doc))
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
    QualityTab #quality_why { height: auto; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("question_mark", "explain", "explain"),
        Binding("left", "view_step(-1)", "previous view", priority=True),
        Binding("right", "view_step(1)", "next view", priority=True),
    ]
    #: The views left to right; ← → move between them (TUI-15).
    VIEWS = ("summary", "layers")

    def __init__(self, reader: Callable[[], Awaitable[dict[str, Any]]] | None = None, **kw: object) -> None:
        """Keep the reader that fetches the quality document."""
        super().__init__(**kw)  # type: ignore[arg-type]
        self.reader = reader or read_quality
        self.doc: dict[str, Any] = {}
        self.open_layers: frozenset[str] = frozenset()
        self.keys: list[str] = []
        self.reading = False
        self.why = ""
        self.view = "summary"
        self.row = 0
        self.grid_of: dict[str, Any] | None = None
        self.layer_grid: tuple[quality_layers.Columns, quality_layers.Rows] = ([], [])

    def compose(self) -> ComposeResult:
        """A title, the tree, and the line naming the bottleneck."""
        yield Static(quality_head.head({}), id="quality_head")
        yield QualityTable(id="quality_t", cursor_type="row", zebra_stripes=True)
        yield Static("Measuring the code...", id="quality_why")

    def on_mount(self) -> None:
        """The columns, before any document arrives."""
        table = self.query_one("#quality_t", DataTable)
        self._columns(quality_rows.COLUMNS)
        # Hidden until its rows arrive: an empty table still draws every line of its height,
        # which kept the key that shows the tab near 0.2 s on a loaded machine.
        table.display = False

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
        self.reading = False
        self.doc = doc
        self.query_one("#quality_head", Static).update(quality_head.head(doc))
        self.draw()
        self._grid()  # built as the document arrives, so → onto the grid only draws it

    def _grid(self) -> tuple[quality_layers.Columns, quality_layers.Rows]:
        """The grid of the current document, built once: the cells' identity keeps their drawing."""
        if self.grid_of is not self.doc:
            self.grid_of, self.layer_grid = self.doc, quality_layers.grid(self.doc)
        return self.layer_grid

    def _columns(self, columns: Iterable[tuple[str, int]]) -> None:
        table = self.query_one("#quality_t", DataTable)
        for label, width in columns:
            table.add_column(label, width=width)

    def action_view_step(self, step: int) -> None:
        """← → move to the view left or right of this one, wrapping round."""
        self.view = self.VIEWS[(self.VIEWS.index(self.view) + step) % len(self.VIEWS)]
        table = self.query_one("#quality_t", DataTable)
        table.clear(columns=True)
        self.keys = []
        if self.view == "layers":
            columns, _ = self._grid()
            self._columns(columns)
        else:
            self._columns(quality_rows.COLUMNS)
        self.draw()

    def _rows(self) -> list[tuple[str, list[Text]]]:
        if self.view == "layers":
            return self._grid()[1]
        return list(quality_rows.tree(self.doc, self.open_layers))

    def draw(self) -> None:
        """Draw the current view of the document, keeping the cursor on the row it was on."""
        table = self.query_one("#quality_t", DataTable)
        here = self.keys[table.cursor_row] if 0 <= table.cursor_row < len(self.keys) else "system"
        rows = self._rows()
        if self.view == "layers" and not table.columns:
            self._columns(self._grid()[0])
        table.clear()
        for key, cells in rows:
            table.add_row(*cells, key=key)
        self.keys = [key for key, _ in rows]
        if here in self.keys:
            table.move_cursor(row=self.keys.index(here))
        else:
            first = next((i for i, k in enumerate(self.keys) if quality_layers.selectable(k)), 0)
            table.move_cursor(row=first)
        self.row = table.cursor_row
        if rows and not table.display:
            # An empty document has no rows: showing the table would only lay out
            # and draw its empty lines, which put the Tab onto the tab near 0.2 s.
            table.display = True
            if self.has_focus:
                table.focus()
        why = (
            quality_rows.bottleneck(self.doc)
            or "No quality document kept yet: run dev-org quality in a dev-org checkout."
        )
        if why != self.why:
            # Folding a layer keeps the line; updating it anyway costs a layout pass per Enter.
            self.why = why
            self.query_one("#quality_why", Static).update(why)

    @on(DataTable.RowSelected, "#quality_t")
    def _fold(self, event: DataTable.RowSelected) -> None:
        """Enter on a layer folds its modules out or in; nothing on this tab opens a screen."""
        event.stop()
        layer = str(event.row_key.value or "").split("/")[0]
        if self.view != "summary" or not layer or layer == "system":
            return
        self.open_layers = self.open_layers ^ {layer}
        table = self.query_one("#quality_t", DataTable)
        self.keys[table.cursor_row] = layer  # the cursor stays on the layer it folded
        self.draw()

    def action_explain(self) -> None:
        """'?' explains the columns, left to right, and where the system stands."""
        body = quality_layers.explain(self.doc) if self.view == "layers" else None
        self.app.push_screen(Explain(self.doc, body))

    @on(DataTable.RowHighlighted, "#quality_t")
    def _skip_lines(self, event: DataTable.RowHighlighted) -> None:
        """The cursor steps over the lines between levels and the levels row, in the way it moved."""
        table = self.query_one("#quality_t", DataTable)
        here = event.cursor_row
        if 0 <= here < len(self.keys) and not quality_layers.selectable(self.keys[here]):
            step = 1 if here >= self.row else -1
            target = self._next_selectable(here, step)
            if target is None:
                target = self._next_selectable(here, -step)
            if target is not None:
                table.move_cursor(row=target)
                here = target
        self.row = here

    def _next_selectable(self, start: int, step: int) -> int | None:
        i = start + step
        while 0 <= i < len(self.keys):
            if quality_layers.selectable(self.keys[i]):
                return i
            i += step
        return None
