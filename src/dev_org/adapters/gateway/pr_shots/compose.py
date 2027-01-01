"""One picture per changed screen: the whole window before and after, side by side (issue #5727).

A reader needs the context round a change, so a close-up is never drawn
(section 6 of the specification). Each changed screen becomes one SVG: the
whole before window on the left under a red BEFORE heading, the whole after
window on the right under a green AFTER heading, 40 px apart, with a red box
round every changed run of cells on both. The changes come from the screens'
text, cell by cell (:mod:`dev_org.adapters.gateway.pr_shots.cells`), so a faint label
is never missed (issue #5713).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.pr_shots import cells

if TYPE_CHECKING:
    from collections.abc import Mapping

    from dev_org.adapters.gateway.pr_shots.cells import Grid, Run

#: The space between the two windows, and round the picture's edge.
GAP = 40
#: How far a box stands outside the cells it marks.
PAD = 8
#: The height of a window's heading.
HEADING = 32
RED, GREEN, BACKGROUND = "#ff4d4d", "#3fb950", "#0d1117"
BEFORE, AFTER = "BEFORE (main)", "AFTER (this pull request)"

_ROOT = re.compile(r"<svg[^>]*>(.*)</svg>\s*$", re.DOTALL)
_IDS = re.compile(r"terminal-(\d+)")


@dataclass(frozen=True)
class Side:
    """One side of a screen: its picture's inside, its heading, and the heading's colour."""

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
    return _side_by_side(grid, sides, _boxes(grid, changed))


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


def _side_by_side(grid: Grid, sides: tuple[Side, Side], boxes: str) -> str:
    """Both whole windows in a row, each under its heading, with the boxes drawn on each."""
    top = GAP + HEADING + 8
    parts, x = [], float(GAP)
    for side in sides:
        parts.append(
            f'<text x="{x:g}" y="{GAP + HEADING - 6:g}" fill="{side.colour}"'
            f' font-family="arial, sans-serif" font-size="26" font-weight="bold">{side.heading}</text>'
            f'<svg x="{x:g}" y="{top:g}" width="{grid.width:g}" height="{grid.height:g}"'
            f' viewBox="0 0 {grid.width:g} {grid.height:g}">{side.body}{boxes}</svg>'
        )
        x += grid.width + GAP
    height = top + grid.height + GAP
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {x:g} {height:g}"'
        f' width="{x:g}" height="{height:g}">'
        f'<rect width="100%" height="100%" fill="{BACKGROUND}"/>' + "".join(parts) + "</svg>\n"
    )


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
