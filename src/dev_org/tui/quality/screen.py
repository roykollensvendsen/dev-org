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
from dev_org.tui import quality_head
from dev_org.tui.quality import complexity as quality_complexity
from dev_org.tui.quality import modules as quality_modules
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
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("question_mark", "explain", "explain"),
        Binding("left", "view(-1)", "previous view", priority=True, show=False),
        Binding("right", "view(1)", "next view", priority=True, show=False),
        Binding("s", "sort(1)", "sort →"),
        Binding("S", "sort(-1)", "sort ←"),
    ]
    #: The views built so far, left to right; the arrows move between them (TUI-13).
    BUILT = ("Summary", "Modules", "Complexity")

    def __init__(self, reader: Callable[[], Awaitable[dict[str, Any]]] | None = None, **kw: object) -> None:
        """Keep the reader that fetches the quality document."""
        super().__init__(**kw)  # type: ignore[arg-type]
        self.reader = reader or read_quality
        self.doc: dict[str, Any] = {}
        self.open_layers: frozenset[str] = frozenset()
        self.keys: list[str] = []
        self.reading = False
        self.why: str | Text = ""
        self.view = "Summary"
        self.sort_on = quality_modules.SORT_ON

    def compose(self) -> ComposeResult:
        """A title, the tree, and the line naming the bottleneck."""
        yield Static(quality_head.head({}), id="quality_head")
        yield QualityTable(id="quality_t", cursor_type="row", zebra_stripes=True)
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
        self.draw_head()
        self.draw()

    def draw_head(self) -> None:
        """The line of views with the chosen one marked, and the chosen view's title."""
        titles = {"Modules": quality_modules.title, "Complexity": quality_complexity.title}
        text = titles[self.view](self.doc) if self.view in titles else quality_head.TITLE
        self.query_one("#quality_head", Static).update(quality_head.head(self.doc, self.view, text))

    def action_view(self, by: int) -> None:
        """Left and right move to the previous or next view built so far."""
        self.view = self.BUILT[(self.BUILT.index(self.view) + by) % len(self.BUILT)]
        table = self.query_one("#quality_t", DataTable)
        table.clear(columns=True)
        if self.view == "Modules":
            for index, (_, width, _) in enumerate(quality_modules.COLUMNS):
                table.add_column(quality_modules.header(index, self.sort_on), width=width)
        elif self.view == "Complexity":
            for label, width in quality_complexity.COLUMNS:
                table.add_column(label, width=width)
        else:
            for label, width in quality_rows.COLUMNS:
                table.add_column(label, width=width)
        self.keys = []
        self.draw_head()
        self.draw()

    def action_sort(self, by: int) -> None:
        """'s' sorts Modules on the next column, 'S' on the previous; the cursor stays on its module."""
        if self.view != "Modules":
            return
        self.sort_on = quality_modules.step(self.sort_on, by)
        table = self.query_one("#quality_t", DataTable)
        for index, column in enumerate(table.columns.values()):
            column.label = quality_modules.header(index, self.sort_on)
        self.draw()

    def view_rows(self) -> list[tuple[str, list[Any]]]:
        """The chosen view's rows: the modules sorted, or the tree of layers."""
        if self.view == "Modules":
            return list(quality_modules.rows(self.doc, self.sort_on))
        if self.view == "Complexity":
            return list(quality_complexity.rows(self.doc))
        return list(quality_rows.tree(self.doc, self.open_layers))

    def bottom_line(self) -> str | Text:
        """Under the table: how complexity spreads in Complexity, the system's bottleneck elsewhere."""
        if self.view == "Complexity":
            return quality_complexity.spread(self.doc)
        return (
            quality_rows.bottleneck(self.doc)
            or "No quality document kept yet: run dev-org quality in a dev-org checkout."
        )

    def draw(self) -> None:
        """Draw the view's rows from the document, keeping the cursor on the row it was on."""
        table = self.query_one("#quality_t", DataTable)
        here = self.keys[table.cursor_row] if 0 <= table.cursor_row < len(self.keys) else "system"
        rows = self.view_rows()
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
        why = self.bottom_line()
        if why != self.why:
            # Folding a layer keeps the line; updating it anyway costs a layout pass per Enter.
            self.why = why
            self.query_one("#quality_why", Static).update(why)

    @on(DataTable.RowSelected, "#quality_t")
    def _fold(self, event: DataTable.RowSelected) -> None:
        """Enter on a layer folds its modules out or in; nothing on this tab opens a screen."""
        event.stop()
        if self.view != "Summary":
            return
        layer = str(event.row_key.value or "").split("/")[0]
        if not layer or layer == "system":
            return
        self.open_layers = self.open_layers ^ {layer}
        table = self.query_one("#quality_t", DataTable)
        self.keys[table.cursor_row] = layer  # the cursor stays on the layer it folded
        self.draw()

    def action_explain(self) -> None:
        """'?' explains the columns, left to right, and where the system stands."""
        self.app.push_screen(Explain(self.doc))
