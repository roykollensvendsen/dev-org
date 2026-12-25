"""The pull request hold rules moved out of the board (issue #4075).

The board's selection stayed responsible for choosing the next issue; working
out from the open pull requests which issues they hold is one job apart, and
it sat in ``core/board.py`` where every change touched a file 28 modules
depend on and nudged it toward the size limit. These tests pin the move: the
rules live in ``dev_org.core.board_holds``, the board re-exports the public
names so its callers keep working, the production callers import the new
module directly, and the board stays under 730 lines.
"""

from __future__ import annotations

import pathlib
import re

from dev_org.core.board import (
    __all__ as board_all,
)
from dev_org.core.board import (
    closed_by_body,
    issues_held_by_open_prs,
    issues_held_by_ready_prs,
    pr_claims,
)
from dev_org.core.board_holds import closed_by_body as holds_closed
from dev_org.core.board_holds import issues_held_by_open_prs as holds_open
from dev_org.core.board_holds import issues_held_by_ready_prs as holds_ready
from dev_org.core.board_holds import pr_claims as holds_claims
from dev_org.core.quality import profile as quality_profile

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"

#: The five hold rules the move pulled out of the board (issue #4075).
HELD_FUNCTIONS = (
    "closed_by_body",
    "issues_held_by_open_prs",
    "issues_held_by_ready_prs",
    "pr_claims",
    "_kept_for_retry",
)

#: The four public names the board keeps re-exporting for its callers and tests.
PUBLIC_NAMES = ("closed_by_body", "issues_held_by_open_prs", "issues_held_by_ready_prs", "pr_claims")

#: The production callers moved to the new module by name (issue #4075).
SOURCE_CALLERS = (
    SOURCE / "gateway" / "board_read" / "reads.py",
    SOURCE / "core" / "ready_on_ci_round.py",
    SOURCE / "loop_wiring" / "refill_step.py",
)


def test_the_five_hold_rules_live_in_their_own_module() -> None:
    module = (SOURCE / "core" / "board_holds.py").read_text(encoding="utf-8")
    for name in HELD_FUNCTIONS:
        assert re.search(rf"^def {name}\(", module, re.MULTILINE), name


def test_the_board_re_exports_the_four_public_names_for_its_callers() -> None:
    # The re-export is the very same function, so behaviour cannot drift (issue #4075).
    assert closed_by_body is holds_closed
    assert issues_held_by_open_prs is holds_open
    assert issues_held_by_ready_prs is holds_ready
    assert pr_claims is holds_claims
    # Each public name still stands in the board's declared public surface.
    for name in PUBLIC_NAMES:
        assert name in board_all, name


def test_the_source_callers_import_the_hold_rules_from_the_new_module() -> None:
    for path in SOURCE_CALLERS:
        text = path.read_text(encoding="utf-8")
        assert "from dev_org.core.board_holds import" in text, path


def test_the_hold_rules_are_core_common_in_the_quality_profile() -> None:
    assert quality_profile.CLEAN.layer_of("core.board_holds") == "core-common"
    assert quality_profile.CLEAN.layer_of("core.labels") == "core-common"


def test_the_board_stays_under_730_lines() -> None:
    lines = (SOURCE / "core" / "board.py").read_text(encoding="utf-8").count("\n") + 1
    assert lines < 730
