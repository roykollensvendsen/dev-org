"""Reads a picture of a table and finds numbers that stand outside their column (issue #3113).

The picture is read as ``rsvg-convert`` shows it: the blanks a run of text starts
with are dropped, so the run's own place is all that keeps a number right.
"""

from __future__ import annotations

import html
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from rich.text import Text
    from textual.widgets import DataTable

RUN = re.compile(r'<text [^>]*x="([0-9.]+)" y="([0-9.]+)" textLength[^>]*>([^<]*)</text>')
#: The width of one character, the height of one line and the first line's foot, as Rich draws them.
CELL, LINE, FOOT = 12.2, 24.4, 20


def read(svg: str) -> dict[int, str]:
    """The text of each line of the screen, every run at its own place without its first blanks."""
    lines: dict[int, str] = {}
    for x, y, chars in RUN.findall(svg):
        line = round((float(y) - FOOT) / LINE)
        text = html.unescape(chars).replace("\xa0", " ").lstrip()
        lines[line] = lines.get(line, "").ljust(round(float(x) / CELL)) + text
    return lines


def number_columns(table: DataTable[Any]) -> dict[int, tuple[int, int]]:
    """Each number column's index, with its place across the screen and its width.

    The label is right-aligned, or fills its column as the layer grid's numbers do.
    """
    found = {}
    left = table.content_region.x
    for index, column in enumerate(table.ordered_columns):
        if column.label.justify == "right" or column.label.cell_len == column.width:
            found[index] = (left + table.cell_padding, column.width)
        left += column.get_render_width(table)
    return found


def column_cells(table: DataTable[Any], index: int) -> list[Text]:
    """The header and every row's cell of one column, as far down as the screen shows."""
    shown = min(table.row_count, table.content_region.height - 1)
    return [table.ordered_columns[index].label, *(table.get_row_at(i)[index] for i in range(shown))]


def misplaced(svg: str, table: DataTable[Any]) -> list[str]:
    """Every header or number that does not end at its column's right edge."""
    lines, top = read(svg), table.content_region.y
    wrong = []
    for index, (left, width) in number_columns(table).items():
        for row, cell in enumerate(column_cells(table, index)):
            if cell.justify != "right" and cell.cell_len != width:  # a text, not a number
                continue
            want = cell.plain[:width].rjust(width)
            got = lines.get(top + row, "").ljust(left + width)[left : left + width]
            if got != want:
                wrong.append(f"column {index}, line {row}: want {want!r}, got {got!r}")
    return wrong


def mixed_columns(table: DataTable[Any]) -> list[int]:
    """The number columns that hold a coloured and a plain value."""
    return [
        index
        for index in number_columns(table)
        if {bool(str(cell.style)) for cell in column_cells(table, index)[1:]} == {True, False}
    ]
