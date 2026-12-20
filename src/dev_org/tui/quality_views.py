"""Which of the Quality tab's views is drawn, and with which columns and rows (issue #1698).

The tab shows one view at a time in one table; left and right step between
the views built so far. Summary is the grade tree (issue #1668), Modules the
measures per module (TUI-13). A view not built yet is named in the line of
views but never stepped to.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.tui import quality_head, quality_modules, quality_rows

if TYPE_CHECKING:
    from rich.text import Text
    from textual.widgets import DataTable

#: The views the tab draws, in the order of the line of views.
BUILT = ("Summary", "Modules")
#: The views 's' and 'S' sort; Summary is a tree and keeps its order.
SORTABLE = frozenset({"Modules"})


def columns(table: DataTable[Any], view: str, sort_on: int) -> None:
    """Give the table the view's columns, the sorted one marked."""
    if view == "Modules" and len(table.columns) == len(quality_modules.COLUMNS):
        # Only the mark moved: relabel in place, as laying out new columns cost a third of a key.
        for column, (label, _) in zip(table.ordered_columns, quality_modules.headers(sort_on), strict=True):
            column.label = label
        table.refresh()
        return
    table.clear(columns=True)
    if view == "Modules":
        for label, width in quality_modules.headers(sort_on):
            table.add_column(label, width=width)
        return
    for name, size in quality_rows.COLUMNS:
        table.add_column(name, width=size)


def rows(doc: dict[str, Any], view: str, open_layers: frozenset[str], sort_on: int) -> list[quality_rows.Row]:
    """The view's rows, each with its key."""
    if view == "Modules":
        return quality_modules.rows(doc, sort_on)
    return quality_rows.tree(doc, open_layers)


def head(doc: dict[str, Any], view: str) -> Text:
    """The two lines over the table, naming the view and its title."""
    if view == "Modules":
        return quality_head.head(doc, view, quality_modules.title(doc))
    return quality_head.head(doc, view)
