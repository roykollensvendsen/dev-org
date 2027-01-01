"""The pull request hold rules moved out of the board (issue #4075).

The board's selection stayed responsible for choosing the next issue; working
out from the open pull requests which issues they hold is one job apart, and
it sat in ``core/board.py`` where every change touched a file 28 modules
depend on and nudged it toward the size limit. These tests pin the move: the
rules live in ``dev_org.model.board.board_holds``, the board no longer passes the
public names on (issue #4864), the production callers import the new
module directly, and the board stays under 735 lines.
"""

from __future__ import annotations

import pathlib
import re

from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.model.board.board import (
    __all__ as board_all,
)

SOURCE = pathlib.Path(__file__).resolve().parents[7] / "src" / "dev_org"

#: The five hold rules the move pulled out of the board (issue #4075).
HELD_FUNCTIONS = (
    "closed_by_body",
    "issues_held_by_open_prs",
    "issues_held_by_ready_prs",
    "pr_claims",
    "_kept_for_retry",
)

#: The four public names callers take from dev_org.core.board_holds (issue #4864).
PUBLIC_NAMES = ("closed_by_body", "issues_held_by_open_prs", "issues_held_by_ready_prs", "pr_claims")

#: The production callers moved to the new module by name (issue #4075).
SOURCE_CALLERS = (
    SOURCE / "adapters" / "gateway" / "board_read" / "reads.py",
    SOURCE / "core" / "merge" / "drafts" / "ready_on_ci_round.py",
    SOURCE / "service" / "loop" / "loop_wiring" / "refill_step.py",
)


def test_the_five_hold_rules_live_in_their_own_module() -> None:
    module = (SOURCE / "model" / "board" / "board_holds.py").read_text(encoding="utf-8")
    for name in HELD_FUNCTIONS:
        assert re.search(rf"^def {name}\(", module, re.MULTILINE), name


def test_the_board_no_longer_passes_the_four_public_names_on() -> None:
    # A re-export only moves an import without cutting it (issue #4864).
    for name in PUBLIC_NAMES:
        assert name not in board_all, name


def test_the_source_callers_import_the_hold_rules_from_the_new_module() -> None:
    for path in SOURCE_CALLERS:
        text = path.read_text(encoding="utf-8")
        assert "from dev_org.model.board.board_holds import" in text, path


def test_the_hold_rules_are_core_common_in_the_quality_profile() -> None:
    assert quality_profile.CLEAN.layer_of("model.board.board_holds") == "core-common"
    assert quality_profile.CLEAN.layer_of("model.names.labels") == "core-common"


#: The board's size limit: 730 until import paths grew in the folder move (ADR-DEV-047).
BOARD_LIMIT = 735


def test_the_board_stays_under_735_lines() -> None:
    lines = (SOURCE / "model" / "board" / "board.py").read_text(encoding="utf-8").count("\n") + 1
    assert lines < BOARD_LIMIT
