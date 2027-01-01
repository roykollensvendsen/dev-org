"""The overview's exact rows at every window height (TMUX-R13, issue #2797).

The expected rows were taken from the overview as it was drawn before its
fitting was split into steps, so a change in any row at any height shows here.
"""

from __future__ import annotations

import ast
from datetime import UTC, datetime
from pathlib import Path

import pytest

from dev_org.adapters.agents import quality_python
from dev_org.core.observe.views.views import overview

READ_AT = datetime(2026, 12, 22, 8, 31, 0, tzinfo=UTC)

HEAD = ["2 need you", "example/shop, read 09:31:00 CET", "loop running; board, log, engine ok", ""]
RUNNING = ["RUNNING 1 of 2", "  ● #13 running 9m of 30m"]
CHECKING = ["CHECKING 1", "  ◷ #12 checking: pull request open"]
NEXT = ["NEXT 2 ready, 0 waiting", "  ○ #14 ready", "  ○ #17 ready"]
TODAY = ["TODAY 1 merged, 0 failed, 0 partial", "  ✓ #11 done: 09:20"]
NEEDS = ["", "NEEDS YOU 2"]
OLDEST = [
    "◐ #16 Orders can be exported as a spreadsheet",
    "  partial: must be split",
    "  dev-org show 16",
]
NEWEST = ["? #15 Choose between card and invoice", "  needs you: a question waits"]

BLOCKS = [*RUNNING, *CHECKING, *NEXT, *TODAY]
HEADINGS = [RUNNING[0], CHECKING[0], NEXT[0], TODAY[0]]
#: The blocks after TODAY, then NEXT, then CHECKING gave way to their heading.
NO_TODAY = [*RUNNING, *CHECKING, *NEXT, TODAY[0]]
NO_NEXT = [*RUNNING, *CHECKING, NEXT[0], TODAY[0]]
NO_CHECKING = [*RUNNING, CHECKING[0], NEXT[0], TODAY[0]]

ALL_NEEDS = [*NEEDS, *OLDEST, *NEWEST]
ONE_NEED = [*HEAD, *HEADINGS, *NEEDS, *OLDEST, "and 1 more: dev-org status"]
NO_NEED = [*HEAD, *HEADINGS, *NEEDS, "and 2 more: dev-org status"]

#: The rows at each height, before blank rows fill the window.
WITH_NEEDS = {
    22: [*HEAD, *BLOCKS, *ALL_NEEDS],
    21: [*HEAD, *BLOCKS, *ALL_NEEDS],
    20: [*HEAD, *BLOCKS, *ALL_NEEDS],
    19: [*HEAD, *NO_TODAY, *ALL_NEEDS],
    18: [*HEAD, *NO_NEXT, *ALL_NEEDS],
    17: [*HEAD, *NO_NEXT, *ALL_NEEDS],
    16: [*HEAD, *NO_CHECKING, *ALL_NEEDS],
    15: [*HEAD, *HEADINGS, *ALL_NEEDS],
    14: ONE_NEED,
    13: NO_NEED,
    12: NO_NEED,
    11: NO_NEED,
    **{height: NO_NEED[:height] for height in range(1, 11)},
}
WITHOUT_NEEDS = {
    15: [*HEAD, *BLOCKS],
    14: [*HEAD, *BLOCKS],
    13: [*HEAD, *BLOCKS],
    12: [*HEAD, *NO_TODAY],
    11: [*HEAD, *NO_NEXT],
    10: [*HEAD, *NO_NEXT],
    9: [*HEAD, *NO_CHECKING],
    8: [*HEAD, *HEADINGS],
    **{height: [*HEAD, *HEADINGS][:height] for height in range(1, 8)},
}
CASES = [
    pytest.param(status, height, rows, id=f"{name}-{height}")
    for name, status, table in (
        ("needs", [*HEAD, *BLOCKS, *ALL_NEEDS], WITH_NEEDS),
        ("no-needs", [*HEAD, *BLOCKS], WITHOUT_NEEDS),
    )
    for height, rows in sorted(table.items())
]


@pytest.mark.parametrize(("status", "height", "rows"), CASES)
def test_the_overview_draws_these_exact_rows_at_each_height(
    status: list[str], height: int, rows: list[str]
) -> None:
    """Every height from one row to taller than the text draws exactly these rows."""
    padded = [*rows, *[""] * (height - len(rows))]
    assert overview.render_overview(status, height=height, read_at=READ_AT) == padded


def test_choosing_blocks_and_needs_are_separate_steps_within_complexity_ten() -> None:
    """Every function in the file is measured the way the quality report measures it."""
    tree = ast.parse(Path(overview.__file__).read_text(encoding="utf-8"))
    measured = {
        node.name: quality_python.complexity(node)
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
    }

    assert {"_shrink_blocks", "_needs_that_fit", "render_overview"} <= set(measured)
    assert {name: value for name, value in measured.items() if value > 10} == {}
