"""Find what changed between two pictures of a screen, cell by cell (issue #5713).

A picture of the view is an SVG that Rich writes: one ``<text>`` element per
stretch of characters, placed on a grid of terminal cells. Comparing the
pictures' pixels misses a faint label, so the characters are read back onto
that grid and compared one cell at a time.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

#: Rich draws a character this many font sizes wide.
CHAR_ASPECT = 0.61
#: Rich's first line starts this far below the terminal's top edge.
LINE_TOP = 1.5
#: Two changed runs this many cells apart, or closer, belong to one area.
NEAR = 3

_VIEW_BOX = re.compile(r'viewBox="0 0 ([0-9.]+) ([0-9.]+)"')
_ORIGIN = re.compile(
    r'<g transform="translate\(([0-9.]+),\s*([0-9.]+)\)" clip-path="url\(#[\w-]+-clip-terminal\)"'
)
_FONT = re.compile(r"font-size: ([0-9.]+)px;\s*line-height: ([0-9.]+)px")
_TEXT = re.compile(r"<text ([^>]*)>(.*?)</text>", re.DOTALL)
_X = re.compile(r'\bx="([0-9.]+)"')
_LINE = re.compile(r"-line-(\d+)\)")

Cells = dict[tuple[int, int], str]


@dataclass(frozen=True)
class Grid:
    """Where a picture's cells lie, in the picture's own units."""

    width: float
    height: float
    left: float
    top: float
    cell: float
    line: float

    def box(self, row: int, first: int, last: int) -> tuple[float, float, float, float]:
        """The rectangle ``x, y, width, height`` of cells ``first..last`` on ``row``."""
        x = self.left + first * self.cell
        y = self.top + LINE_TOP + row * self.line
        return x, y, (last - first + 1) * self.cell, self.line


@dataclass(frozen=True)
class Run:
    """Changed cells side by side on one row, from column ``first`` to ``last``."""

    row: int
    first: int
    last: int


@dataclass(frozen=True)
class Area:
    """A rectangle of cells holding changed runs near each other."""

    top: int
    bottom: int
    left: int
    right: int


def grid(svg: str) -> Grid:
    """The cell grid of a Rich picture; a ValueError when it is not one."""
    size, origin, font = _VIEW_BOX.search(svg), _ORIGIN.search(svg), _FONT.search(svg)
    if size is None or origin is None or font is None:
        msg = "not a picture of a terminal"
        raise ValueError(msg)
    width, height = (float(v) for v in size.groups())
    left, top = (float(v) for v in origin.groups())
    return Grid(width, height, left, top, float(font[1]) * CHAR_ASPECT, float(font[2]))


def cells(svg: str, where: Grid) -> Cells:
    """Each character the picture shows, keyed by its ``(row, column)``."""
    found: Cells = {}
    for attributes, content in _TEXT.findall(svg):
        line, x = _LINE.search(attributes), _X.search(attributes)
        if line is None or x is None:
            continue
        row, column = int(line[1]), round(float(x[1]) / where.cell)
        for offset, char in enumerate(html.unescape(content).replace("\xa0", " ")):
            found[row, column + offset] = char
    return found


def runs(before: Cells, after: Cells) -> list[Run]:
    """The runs of cells whose character differs, row by row, left to right."""
    changed = sorted(
        key for key in before.keys() | after.keys() if before.get(key, " ") != after.get(key, " ")
    )
    found: list[Run] = []
    for row, column in changed:
        if found and found[-1].row == row and found[-1].last == column - 1:
            found[-1] = Run(row, found[-1].first, column)
        else:
            found.append(Run(row, column, column))
    return found


def areas(changed: list[Run]) -> list[Area]:
    """The runs gathered into areas, each run joining the first area it lies near."""
    found: list[Area] = []
    for run in changed:
        index = next((i for i, area in enumerate(found) if _near(area, run)), None)
        if index is None:
            found.append(Area(run.row, run.row, run.first, run.last))
            continue
        area = found[index]
        found[index] = Area(area.top, run.row, min(area.left, run.first), max(area.right, run.last))
    return found


def _near(area: Area, run: Run) -> bool:
    """Whether ``run`` lies on the row below ``area`` or inside it, within a few columns."""
    if run.row > area.bottom + 1:
        return False
    return run.first <= area.right + NEAR and run.last >= area.left - NEAR
