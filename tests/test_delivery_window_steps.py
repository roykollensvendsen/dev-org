"""The delivery window's exact text, held while its drawing is split (issue #2750)."""

from __future__ import annotations

import ast
import pathlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from tests.test_tmux import READ_AT, _committed, _edited, _picked, _started, _win_rec

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.observe.views.views import delivery_window

if TYPE_CHECKING:
    from dev_org.core.observe.log.log import LogRecord


def _working() -> list[LogRecord]:
    """A delivery whose engine edited a file twenty seconds ago."""
    return [_picked(), _started(), _edited(13, ["shop/templates/cart.html"], "2026-12-02T08:30:40Z")]


def _checking() -> list[LogRecord]:
    """A delivery whose engine is done and whose pull request runs its checks."""
    ended = {
        "duration_s": 583,
        "stop_reason": "finished",
        "ended_by": "engine",
        "commits": 1,
        "used": {"engine_s": 583, "tokens": 1000, "money": None},
    }
    opened = {"pr": 14, "url": "https://example.invalid/pr/14", "draft": False, "labels": []}
    return [
        _picked(),
        _started(),
        _edited(13, ["shop/templates/cart.html"], "2026-12-02T08:27:31Z"),
        _win_rec(
            "session.ended",
            ended,
            issue=13,
            attempt=1,
            when="2026-12-02T08:27:45Z",
            text="finished, 1 commit",
            claimed=("used",),
        ),
        _committed(),
        _win_rec("pr.opened", opened, issue=13, attempt=1, when="2026-12-02T08:28:40Z", text="#14"),
    ]


def _silent() -> list[LogRecord]:
    """A delivery with only the operator's own words, which are no sign of life."""
    said = {"session": "ses-1", "text": "Keep the totals as they are"}
    return [
        _win_rec("operator.said", said, issue=13, attempt=1, when="2026-12-02T08:25:00Z", text=said["text"])
    ]


@dataclass(frozen=True)
class Case:
    """One delivery's records, the pane's width, and the text it must show."""

    records: list[LogRecord]
    width: int
    text: str


_CASES = {
    "working": Case(
        _working(),
        80,
        """\
● #13 running                                                        since 09:21
Prices show two decimals everywhere
attempt 1, 0 of 3 failed, ends by 09:51
opencode, deepseek-v4-flash, local
seen    09:30 edited shop/templates/cart.html
checked nothing yet
next    engine turn, then local checks
-- log ok, read 09:31:00 CET ---------------------------------------------------
09:21:00 picked        Prices show two decimals everywhere
09:21:02 started       attempt 1: opencode, deepseek-v4-flash, local
09:30:40 edited        shop/templates/cart.html (claimed)

-- #13 needs nothing from you --------------------------------------------------""",
    ),
    "running its checks": Case(
        _checking(),
        80,
        """\
◷ #13 checking                                                       since 09:28
Prices show two decimals everywhere
attempt 1, 0 of 3 failed, no model runs
opencode, deepseek-v4-flash, local
seen    09:27 engine done finished, 1 commit
checked 09:28 PR opened #14
next    checks on PR #14, then merge
-- log ok, read 09:31:00 CET ---------------------------------------------------
09:21:00 picked        Prices show two decimals everywhere
09:21:02 started       attempt 1: opencode, deepseek-v4-flash, local
09:27:31 edited        shop/templates/cart.html (claimed)
09:27:45 engine done   finished, 1 commit
09:27:55 committed     fix: Format every price with two decimals (4 files)
09:28:40 PR opened     #14

-- #13 needs nothing from you --------------------------------------------------""",
    ),
    "running its checks, on a narrow pane": Case(
        _checking(),
        40,
        """\
◷ #13 checking               since 09:28
Prices show two decimals everywhere
attempt 1, 0 of 3 failed, no model runs
opencode, deepseek-v4-flash, local
seen    09:27 finished, 1 commit
checked 09:28 PR opened #14
next    checks on PR #14, then merge
-- log ok, read 09:31:00 CET -----------
earlier: dev-org log 13
09:27:31 edited
  shop/templates/cart.html (claimed)
09:27:45 engine done
  finished, 1 commit
09:27:55 committed
  fix: Format every price with two deci…
09:28:40 PR opened
  #14
-- #13 needs nothing from you ----------""",
    ),
    "no sign of life": Case(
        _silent(),
        80,
        """\
○ #13 ready                                                          since 09:25
title unknown
attempt unknown
engine unknown, model unknown, node unknown
seen    nothing yet
checked nothing yet
next    unknown
-- log ok, read 09:31:00 CET ---------------------------------------------------
09:25:00 said          Keep the totals as they are

-- #13 needs nothing from you --------------------------------------------------""",
    ),
}


@pytest.mark.parametrize("name", _CASES)
def test_each_delivery_draws_its_exact_window(name: str) -> None:
    """Every row of the window, at a height that also shows where rows give way."""
    case = _CASES[name]
    expected = case.text.split("\n")
    drawn = delivery_window.render_delivery_window(
        delivery_window.DeliveryInput(
            records=case.records, issue=13, width=case.width, height=len(expected), read_at=READ_AT
        )
    )
    assert drawn == expected


def test_no_function_here_passes_complexity_ten() -> None:
    """The three functions that were split, and every step beside them, stay simple."""
    tree = ast.parse(pathlib.Path(delivery_window.__file__).read_text(encoding="utf-8"))
    found = {node.name: complexity(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert {"_last_sign_time", "_seen_row_value", "render_delivery_window"} <= set(found)
    assert {name: score for name, score in found.items() if score > 10} == {}
