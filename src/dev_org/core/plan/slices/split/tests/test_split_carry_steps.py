"""A failing step of carrying out a split names itself (issue #2218).

``carry_out_split`` runs as a short list of named steps. These tests make
one step refuse at a time, on the board ``split_board.py`` builds, and
read the step's name back from the error.
"""

from __future__ import annotations

import pytest

from dev_org.core.plan.slices.split import SplitError, carry_out_split
from dev_org.core.plan.slices.split.tests.split_board import CRITERIA, NOW
from dev_org.core.plan.slices.split.tests.split_board import issue_body as _body
from dev_org.core.plan.slices.split.tests.split_board import timeout_board as _timeout_board


def test_a_proposal_that_breaks_a_rule_names_the_check_step_and_the_rule() -> None:
    board = _timeout_board()
    board.issues[16]["body"] = _body((*CRITERIA, "A fifth criterion nobody placed."))
    with pytest.raises(SplitError) as refused:
        carry_out_split(board, 16, now=NOW)
    assert refused.value.step == "check the proposal"
    assert str(refused.value).startswith("check the proposal: ")
    assert "criteria-covered" in refused.value.rules


def test_a_delivery_in_flight_names_its_step() -> None:
    board = _timeout_board()
    board.prs[16] = {"number": "19", "draft": False, "labels": []}
    with pytest.raises(SplitError) as refused:
        carry_out_split(board, 16, now=NOW)
    assert refused.value.step == "check no delivery is in flight"


def test_a_missing_proposal_names_the_read_step() -> None:
    board = _timeout_board()
    board.comments[16] = []
    with pytest.raises(SplitError) as refused:
        carry_out_split(board, 16, now=NOW)
    assert refused.value.step == "read the proposal"


def test_a_board_failure_while_creating_is_noted_with_its_step() -> None:
    board = _timeout_board()

    def refuse(**_fields: object) -> str:
        msg = "the board is down"
        raise RuntimeError(msg)

    board.create_issue = refuse  # type: ignore[method-assign]
    with pytest.raises(RuntimeError) as failed:
        carry_out_split(board, 16, now=NOW)
    assert "while carrying out a split, in the step: create the parts" in (failed.value.__notes__ or [])
