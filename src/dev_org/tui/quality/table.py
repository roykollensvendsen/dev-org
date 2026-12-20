"""The Quality tab's grade table, which keeps each cell's drawing while the cell is unchanged (issue #1668).

Textual's table forgets every drawn cell when anything changes, its focus
included, so coming back to the tab drew all its visible cells again: about a
quarter of a second on a loaded machine, for a screen that looks the same.
This table keeps a cell's drawing as long as the cell object, its place and
its look are the same, and draws only what is new.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar, Unpack, override

from rich.segment import Segment
from rich.style import Style
from rich.text import Text
from textual.binding import Binding, BindingType
from textual.cache import LRUCache
from textual.geometry import Size
from textual.reactive import Reactive

from dev_org.tui.widgets import Table

if TYPE_CHECKING:
    from collections.abc import Iterable

    from textual.widgets.data_table import RowKey

    from dev_org.tui.widgets import _TableArgs

#: Enough drawn cells for every row of a large checkout, in both looks (focused or not).
KEPT_CELLS = 6000


class QualityTable(Table):
    """The grade tree; Enter folds a layer out or in instead of opening a row."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("enter", "select_cursor", "fold out/in")]
    #: Textual lays out the whole screen when the rows' size changes; this table's own size is
    #: set by the tab, so only its scroll bar needs to follow, and that layout was most of an Enter.
    virtual_size: Reactive[Size] = Reactive(Size(0, 0), layout=False)

    def watch_virtual_size(self, new: Size) -> None:
        """Follow a new row count with the scroll bar alone, unless the bar comes or goes."""
        shown = self.show_vertical_scrollbar, self.show_horizontal_scrollbar
        self._scroll_update(new)
        if (self.show_vertical_scrollbar, self.show_horizontal_scrollbar) != shown:
            self.refresh(layout=True)

    def __init__(self, **kwargs: Unpack[_TableArgs]) -> None:
        """A table that also keeps drawn cells across focus changes."""
        super().__init__(**kwargs)
        self._kept: LRUCache[tuple[object, ...], tuple[object, list[list[Segment]]]] = LRUCache(KEPT_CELLS)

    @override
    def _update_dimensions(self, new_rows: Iterable[RowKey]) -> None:
        """Skip measuring new cells when no column takes its width from them.

        Every grade column has a set width, so the measured widths go unused;
        measuring the 67 rows a layer folds out was a tenth of that Enter.
        """
        if not any(column.auto_width for column in self.columns.values()):
            new_rows = [key for key in new_rows if self._needs_measure(key)]
        super()._update_dimensions(new_rows)

    def _needs_measure(self, key: RowKey) -> bool:
        row = self.rows.get(key)
        return row is not None and (row.auto_height or row.label is not None)

    @override
    def _render_cell(  # Textual's own signature
        self,
        row_index: int,
        column_index: int,
        base_style: Style,
        width: int,
        cursor: bool = False,
        hover: bool = False,
    ) -> list[list[Segment]]:
        def draw() -> list[list[Segment]]:
            return super(QualityTable, self)._render_cell(
                row_index, column_index, base_style, width, cursor=cursor, hover=hover
            )

        row_key = self._row_locations.get_key(row_index)
        column_key = self._column_locations.get_key(column_index)
        if row_key is None or column_key is None:  # the header: drawn as Textual draws it
            return draw()
        cell = self._data[row_key][column_key]
        # The drawing carries its row and column for the mouse, so the place is part of the key.
        key = (
            id(cell),
            row_index,
            column_index,
            base_style,
            width,
            cursor,
            hover,
            self._show_hover_cursor,
            self._pseudo_class_state,
        )
        kept = self._kept.get(key)
        if kept is not None and kept[0] is cell:
            return kept[1]
        if isinstance(cell, Text) and self.rows[row_key].height == 1:
            pre, post = self.cell_styles(row_index, column_index, base_style, cursor=cursor, hover=hover)
            lines = [self.draw_line(cell, width, pre, post)]
        else:
            lines = draw()
        self._kept[key] = (cell, lines)
        return lines

    def cell_styles(
        self, row_index: int, column_index: int, base_style: Style, *, cursor: bool, hover: bool
    ) -> tuple[Style, Style | None]:
        """The styles Textual draws a body cell in: under its text, and over it."""
        component_style, post_style = self._get_styles_to_render_cell(
            is_header_cell=False,
            is_row_label_cell=False,
            is_fixed_style_cell=False,  # this table has no fixed rows or columns
            hover=hover,
            cursor=cursor,
            show_cursor=self.show_cursor,
            show_hover_cursor=self._show_hover_cursor,
            has_css_foreground_priority=self.cursor_foreground_priority == "css",
            has_css_background_priority=self.cursor_background_priority == "css",
        )
        meta = Style.from_meta({"row": row_index, "column": column_index})
        return base_style + meta + component_style, post_style

    def draw_line(self, cell: Text, width: int, pre: Style, post: Style | None) -> list[Segment]:
        """One line of text drawn straight into segments, as Textual's padded drawing would show it.

        Textual draws a cell through Rich's padding and line splitting, which costs
        most of a new row; a grade cell is one cropped line, so it needs neither.
        """
        pad = self.cell_padding
        room = max(width - 2 * pad, 0)
        console = self.app.console
        text = cell
        if text.cell_len > room:
            text = cell.copy()
            text.truncate(room, overflow="crop")
        own = console.get_style(text.style) if text.style else Style.null()
        if text.spans:
            inner = list(Segment.apply_style(text.render(console), own))
        else:
            # One style needs no rendering: a tenth of the time, on every cell of a new view.
            inner = [Segment(text.plain, own)]
        # What the text leaves of the cell is blank, outside the text's own style.
        rest = Segment(" " * (pad + room - text.cell_len), Style.null())
        line = [Segment(" " * pad, Style.null()), *inner, rest]
        return list(Segment.apply_style(line, pre, post))
