"""The line of Quality views stays one line at every width (issue #3181).

At the width of the saved pictures every view's name is there in full, two
blanks apart as in the Quality draft demo; on a narrower terminal the line
scrolls to keep the chosen view in sight instead of wrapping.
"""

from __future__ import annotations

import asyncio
from typing import Any

from textual.app import App, ComposeResult
from textual.geometry import Region

from dev_org.tui import quality_head
from dev_org.tui.quality.screen import QualityTab
from dev_org.tui.tests.test_quality_matches_demo import SIZE

NARROW = (60, 30)


async def _empty() -> dict[str, Any]:
    return {}


class _Holder(App[None]):
    def compose(self) -> ComposeResult:
        yield QualityTab(reader=_empty)


def _drawn(size: tuple[int, int], step: int) -> list[str]:
    """The lines the head draws at ``size`` after ``step`` presses of the arrow from Summary."""

    async def go() -> list[str]:
        app = _Holder()
        async with app.run_test(size=size) as pilot:
            tab = app.query_one(QualityTab)
            tab.action_view(step)
            await pilot.pause()
            head = tab.query_one("#quality_head")
            region = Region(0, 0, head.size.width, head.size.height)
            return [strip.text for strip in head.render_lines(region)]

    return asyncio.run(go())


def test_at_the_picture_width_every_view_is_on_one_line() -> None:
    drawn = _drawn(SIZE, 0)
    assert drawn[0].strip() == "  ".join(quality_head.VIEWS)
    assert drawn[1].strip().startswith(quality_head.TITLE)


def test_on_a_narrow_terminal_the_line_scrolls_to_the_chosen_view() -> None:
    last = QualityTab.BUILT[-1]
    drawn = _drawn(NARROW, -1)
    assert len(drawn[0].rstrip()) <= NARROW[0]
    assert drawn[0].rstrip().endswith(f" {last}")
    # The next line is the title, not the rest of the views.
    assert not any(name in drawn[1] for name in quality_head.VIEWS)
    first = _drawn(NARROW, 0)
    assert first[0].startswith(" Summary  Hotspots")
