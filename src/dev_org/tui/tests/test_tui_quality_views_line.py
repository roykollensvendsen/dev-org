"""The line of Quality views stays one line at every width (issue #3181).

At the width of the saved pictures every view's name is there in full, spaced
as the Quality draft demo draws them, with room for its eleventh view; on a narrower
terminal the line scrolls to keep the chosen view in sight instead of
wrapping, and a cut edge shows a mark so a hidden view is never silent.
"""

from __future__ import annotations

import asyncio
from typing import Any

from textual.app import App, ComposeResult
from textual.geometry import Region
from textual.widgets import Tab, TabbedContent, Tabs

from dev_org.tui import quality_head
from dev_org.tui.quality.screen import QualityTab
from dev_org.tui.tests.test_quality_matches_demo import DRAFT, SIZE, _load_demo

NARROW = (60, 30)
#: The view the draft demo adds next (issue #3097); the line must have room for it too.
NEXT = "Sub-levels"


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


def _draft_line() -> str:
    """The line of views as the approved draft demo draws it at the picture width."""

    async def go() -> str:
        app = _load_demo("quality_draft_views_line", DRAFT).Draft()
        async with app.run_test(size=SIZE) as pilot:
            app.query_one(TabbedContent).active = "quality"
            await pilot.pause()
            line = ""
            for tab in app.query_one("#bar", Tabs).query(Tab):
                line = line.ljust(tab.content_region.x) + tab.label_text
            return line

    return asyncio.run(go())


def test_at_the_picture_width_every_view_is_on_one_line() -> None:
    drawn = _drawn(SIZE, 0)
    names = [name for name in quality_head.VIEWS if name in drawn[0]]
    assert names == list(quality_head.VIEWS)
    assert quality_head.CUT not in drawn[0]
    assert drawn[1].strip().startswith(quality_head.TITLE)


def test_the_views_are_spaced_as_the_draft_demo_draws_them() -> None:
    draft = _draft_line()
    assert f" {NEXT} " in draft
    assert len(draft) < SIZE[0]  # the demo's eleventh view fits the same width
    assert _drawn(SIZE, 0)[0].rstrip() == draft.replace(f" {NEXT} ", "")


def test_on_a_narrow_terminal_the_line_scrolls_to_the_chosen_view() -> None:
    last = QualityTab.BUILT[-1]
    drawn = _drawn(NARROW, -1)
    assert len(drawn[0].rstrip()) <= NARROW[0]
    assert drawn[0].rstrip().endswith(f" {last}")
    assert drawn[0].startswith(quality_head.CUT)
    # The next line is the title, not the rest of the views.
    assert not any(name in drawn[1] for name in quality_head.VIEWS)
    first = _drawn(NARROW, 0)
    assert first[0].startswith(" Summary  Hotspots")
    assert first[0].rstrip().endswith(quality_head.CUT)


def test_the_views_take_exactly_one_line_wide_and_narrow() -> None:
    for size in (SIZE, NARROW):
        drawn = _drawn(size, -1)
        assert [any(name in row for name in quality_head.VIEWS[:-1]) for row in drawn[:2]] == [True, False]
        assert len(drawn) == quality_head.LINES


def test_a_view_in_the_middle_shows_a_mark_at_both_cut_edges() -> None:
    line = quality_head.views("Coverage", NARROW[0]).plain
    assert len(line) == NARROW[0]
    assert " Coverage " in line
    assert line[0] == quality_head.CUT
    assert line[-1] == quality_head.CUT
