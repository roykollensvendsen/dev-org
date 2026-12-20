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
from dev_org.tui import quality_complexity, quality_head
from dev_org.tui.quality import rows as quality_rows
from dev_org.tui.quality.table import QualityTable

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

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

    def __init__(self, doc: dict[str, Any]) -> None:
        """Keep the document the dialog explains."""
        super().__init__()
        self.doc = doc

    def compose(self) -> ComposeResult:
        """The explanation, and how to close it."""
        with VerticalScroll(id="explain"):
            yield Static(Text("Quality: what you see", style="bold"))
            yield Static(quality_rows.explain(self.doc))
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
    QualityTab #quality_c { height: 1fr; }
    QualityTab #quality_cfoot { height: auto; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("question_mark", "explain", "explain"),
        Binding("c", "complexity", "complexity"),
    ]

    def __init__(self, reader: Callable[[], Awaitable[dict[str, Any]]] | None = None, **kw: object) -> None:
        """Keep the reader that fetches the quality document."""
        super().__init__(**kw)  # type: ignore[arg-type]
        self.reader = reader or read_quality
        self.doc: dict[str, Any] = {}
        self.open_layers: frozenset[str] = frozenset()
        self.keys: list[str] = []
        self.reading = False
        self.why = ""

    def compose(self) -> ComposeResult:
        """A title, the tree, and the line naming the bottleneck."""
        yield Static(quality_head.head({}), id="quality_head")
        yield QualityTable(id="quality_t", cursor_type="row", zebra_stripes=True)
        # The grade table's own drawing: it keeps drawn cells across the focus change of 'c'.
        funcs = QualityTable(id="quality_c", cursor_type="row", zebra_stripes=True)
        funcs.display = False
        yield funcs
        foot = Static("", id="quality_cfoot")
        foot.display = False
        yield foot
        yield Static("Measuring the code...", id="quality_why")

    def on_mount(self) -> None:
        """The columns, before any document arrives."""
        table = self.query_one("#quality_t", DataTable)
        for label, width in quality_rows.COLUMNS:
            table.add_column(label, width=width)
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
        self._fill_complexity()

    def _fill_complexity(self) -> None:
        # Filled while hidden, when the document arrives: 'c' then only switches tables.
        funcs = self.query_one("#quality_c", DataTable)
        if not funcs.columns:
            for label, width in quality_complexity.COLUMNS:
                funcs.add_column(label, width=width)
        funcs.clear()
        for key, cells in quality_complexity.rows(self.doc):
            funcs.add_row(*cells, key=key)
        self.query_one("#quality_cfoot", Static).update(quality_complexity.footer(self.doc))

    def draw(self) -> None:
        """Draw the tree of the document, keeping the cursor on the row it was on."""
        table = self.query_one("#quality_t", DataTable)
        here = self.keys[table.cursor_row] if 0 <= table.cursor_row < len(self.keys) else "system"
        rows = quality_rows.tree(self.doc, self.open_layers)
        table.clear()
        for key, cells in rows:
            table.add_row(*cells, key=key)
        self.keys = [key for key, _ in rows]
        if here in self.keys:
            table.move_cursor(row=self.keys.index(here))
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
        if not layer or layer == "system":
            return
        self.open_layers = self.open_layers ^ {layer}
        table = self.query_one("#quality_t", DataTable)
        self.keys[table.cursor_row] = layer  # the cursor stays on the layer it folded
        self.draw()

    @on(DataTable.RowSelected, "#quality_c")
    def _stay(self, event: DataTable.RowSelected) -> None:
        """Enter on a function opens nothing yet."""
        event.stop()

    def action_complexity(self) -> None:
        """'c' switches between Summary and Complexity, the worst functions (issue #1699)."""
        tree = self.query_one("#quality_t", DataTable)
        funcs = self.query_one("#quality_c", DataTable)
        foot = self.query_one("#quality_cfoot", Static)
        showing = not funcs.display
        with self.app.batch_update():
            tree.display = not showing and bool(self.keys)
            funcs.display = foot.display = showing
            (funcs if showing else tree).focus()

    def action_explain(self) -> None:
        """'?' explains the columns, left to right, and where the system stands."""
        self.app.push_screen(Explain(self.doc))
