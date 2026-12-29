"""One picture per changed screen: before in red, after in green, changes boxed (issue #5713).

The pictures comment used to put two whole screens side by side, and a
one-line change was hard to find. Each changed screen now becomes one SVG:
a close-up of every changed area first, then both whole screens, each part
under a red BEFORE or a green AFTER heading, with a red box round every
changed run of cells. The changes come from the screens' text, cell by cell
(:mod:`dev_org.gateway.pr_shots.cells`), so a faint label is never missed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.gateway.pr_shots import cells

if TYPE_CHECKING:
    from collections.abc import Mapping

    from dev_org.gateway.pr_shots.cells import Area, Grid, Run

#: The space between the parts of a composed picture, and round its edge.
GAP = 40
#: How far a box stands outside the cells it marks.
PAD = 8
#: The height of a part's heading.
HEADING = 32
#: The cells shown round a changed area in its close-up.
MARGIN_COLUMNS, MARGIN_ROWS = 4, 1
#: A close-up is drawn at most this many times its real size.
ZOOM = 3.0
#: A changed area gets a close-up only when it covers at most this share of the screen.
SMALL = 0.25
RED, GREEN, BACKGROUND = "#ff4d4d", "#3fb950", "#0d1117"
BEFORE, AFTER = "BEFORE (main)", "AFTER (this pull request)"

_ROOT = re.compile(r"<svg[^>]*>(.*)</svg>\s*$", re.DOTALL)
_IDS = re.compile(r"terminal-(\d+)")


@dataclass(frozen=True)
class Side:
    """One side of a screen: its picture's inside, its grid, and its heading."""

    body: str
    heading: str
    colour: str


def compose(before: str, after: str) -> str | None:
    """The composed picture of one screen, or None when its text is the same."""
    grid = cells.grid(after)
    changed = cells.runs(cells.cells(before, cells.grid(before)), cells.cells(after, grid))
    if not changed:
        return None
    sides = (Side(_body(before, "before"), BEFORE, RED), Side(_body(after, "after"), AFTER, GREEN))
    canvas = Canvas(grid.width, _boxes(grid, changed))
    views = [_close_up(grid, area) for area in cells.areas(changed)]
    for view in [v for v in views if v[2] * v[3] <= grid.width * grid.height * SMALL]:
        for side in sides:
            canvas.draw(side, view)
    for side in sides:
        canvas.draw(side, (0.0, 0.0, grid.width, grid.height))
    return canvas.svg()


def composed(before: Mapping[str, bytes], after: Mapping[str, bytes]) -> dict[str, bytes]:
    """The composed picture of each screen both sides draw and whose text differs."""
    found: dict[str, bytes] = {}
    for name, picture in after.items():
        old = before.get(name)
        if old is None or old == picture:
            continue
        made = compose(old.decode("utf-8"), picture.decode("utf-8"))
        if made is not None:
            found[name] = made.encode("utf-8")
    return found


#: A part of a picture to show: ``x, y, width, height`` in the picture's own units.
View = tuple[float, float, float, float]


@dataclass
class Canvas:
    """The composed picture as it grows downwards, one heading and picture at a time."""

    width: float
    boxes: str
    y: float = GAP
    parts: list[str] = field(default_factory=list)

    def draw(self, side: Side, view: View) -> None:
        """Draw a heading, and below it the ``view`` of ``side`` as wide as the whole screen allows."""
        self.parts.append(
            f'<text x="{GAP}" y="{self.y + HEADING - 6:g}" fill="{side.colour}"'
            f' font-family="arial, sans-serif" font-size="26" font-weight="bold">{side.heading}</text>'
        )
        self.y += HEADING + 8
        x, y, w, h = view
        scale = min(ZOOM, self.width / w)
        self.parts.append(
            f'<svg x="{GAP}" y="{self.y:g}" width="{w * scale:g}" height="{h * scale:g}"'
            f' viewBox="{x:g} {y:g} {w:g} {h:g}">{side.body}{self.boxes}</svg>'
        )
        self.y += h * scale + GAP

    def svg(self) -> str:
        """The whole composed picture."""
        width = self.width + 2 * GAP
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:g} {self.y:g}"'
            f' width="{width:g}" height="{self.y:g}">'
            f'<rect width="100%" height="100%" fill="{BACKGROUND}"/>' + "".join(self.parts) + "</svg>\n"
        )


def _close_up(grid: Grid, area: Area) -> View:
    """The part of the picture a changed area's close-up shows, its margin and boxes included."""
    top, left = max(area.top - MARGIN_ROWS, 0), max(area.left - MARGIN_COLUMNS, 0)
    x, y, w, _ = grid.box(top, left, area.right + MARGIN_COLUMNS)
    h = (area.bottom + MARGIN_ROWS - top + 1) * grid.line
    x0, y0 = max(x - PAD, 0.0), max(y - PAD, 0.0)
    return x0, y0, min(x + w + PAD, grid.width) - x0, min(y + h + PAD, grid.height) - y0


def _boxes(grid: Grid, changed: list[Run]) -> str:
    """A red box at least :data:`PAD` outside each changed run."""
    rects = []
    for run in changed:
        x, y, w, h = grid.box(run.row, run.first, run.last)
        rects.append(
            f'<rect class="change" x="{x - PAD:g}" y="{y - PAD:g}" width="{w + 2 * PAD:g}"'
            f' height="{h + 2 * PAD:g}" fill="none" stroke="{RED}" stroke-width="3" rx="4"/>'
        )
    return "".join(rects)


def _body(svg: str, suffix: str) -> str:
    """The inside of a picture, its names made its side's own so the two never clash."""
    inside = _ROOT.search(svg)
    if inside is None:
        msg = "not an SVG picture"
        raise ValueError(msg)
    return _IDS.sub(rf"terminal-\1-{suffix}", inside[1])
