"""The pictures on a pull request also show a project's tabs (issue #2047).

On 19 Dec PR #1908 rebuilt the Quality tab's Summary, and the comment said
no screen of the view changed: the pictures covered only the six sections.
"""

from __future__ import annotations

import functools
import re
from typing import TYPE_CHECKING, Any

from dev_org.tui import shots, shots_tabs
from dev_org.tui.quality import rows as quality_rows

if TYPE_CHECKING:
    import pytest


@functools.cache
def _pictures() -> dict[str, str]:
    """The tab pictures, drawn once for both tests: each drawing costs seconds of processor time."""
    return shots.take_tabs()


def test_the_quality_stats_and_upkeep_tabs_are_drawn_at_the_fixed_size_each_time() -> None:
    pictures = _pictures()
    assert tuple(pictures) == (*(f"tab-{tab}" for tab in shots_tabs.TABS), shots_tabs.RUST_PICTURE)
    assert shots_tabs.TABS == ("quality", "stats", "upkeep")
    words = {
        shots_tabs.RUST_PICTURE: "level 0",
        "tab-quality": "whole system",
        "tab-stats": "Merges",
        "tab-upkeep": "board-loop",
    }
    for name, svg in pictures.items():
        rows = {float(y) for y in re.findall(r'<text [^>]*y="([0-9.]+)"', svg)}
        assert len(rows) == shots.SIZE[1] + 1  # the terminal's rows and the window title
        assert words[name] in shots.screen_text(svg)


def test_a_change_to_the_quality_rows_text_changes_the_quality_picture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = _pictures()
    real = quality_rows.bottleneck

    def changed(doc: dict[str, Any]) -> str:
        return real(doc).replace("bottleneck", "weakest part")

    monkeypatch.setattr(quality_rows, "bottleneck", changed)
    after = shots.take_tabs()
    assert before["tab-quality"] != after["tab-quality"]
    assert "weakest part" in shots.screen_text(after["tab-quality"])
    # Drawn a second time, the other tabs come out the same: the pictures repeat.
    assert before["tab-stats"] == after["tab-stats"]
    assert before["tab-upkeep"] == after["tab-upkeep"]


def test_the_quality_picture_shows_what_decoupling_did_for_deliveries() -> None:
    shown = shots.screen_text(_pictures()["tab-quality"])
    assert "What decoupling did for deliveries" in shown
    assert "31% from 440" in shown  # this week's red first verdicts, beside how many it is read from
    assert "45% from 31" in shown
