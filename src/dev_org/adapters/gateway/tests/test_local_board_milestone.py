"""The local board lists one milestone's issues the way the GitHub board does (issue #3550)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.gateway.local import LocalBoard, LocalBoardAdapter
from dev_org.model.contracts.adapter_contracts.board import MilestoneBoard

if TYPE_CHECKING:
    from pathlib import Path


def _adapter(tmp_path: Path) -> LocalBoardAdapter:
    board = LocalBoard(tmp_path)
    board.save_issue("11", {"external_id": "11", "state": "Done", "milestone": "Iteration 4"})
    board.save_issue(
        "12",
        {
            "external_id": "12",
            "state": "closed",
            "state_reason": "not_planned",
            "milestone": {"title": "Iteration 4"},
        },
    )
    board.save_issue("13", {"external_id": "13", "state": "Ready", "milestone": "Iteration 4"})
    board.save_issue("14", {"external_id": "14", "state": "Done", "milestone": "Iteration 5"})
    return LocalBoardAdapter(board=board)


def test_the_local_board_lists_only_the_milestones_issues_open_and_closed(tmp_path: Path) -> None:
    issues = _adapter(tmp_path).milestone_issues("Iteration 4")
    assert issues == [
        {"number": "11", "state": "closed", "state_reason": "", "criteria_count": 0},
        {"number": "12", "state": "closed", "state_reason": "not_planned", "criteria_count": 0},
        {"number": "13", "state": "open", "state_reason": "", "criteria_count": 0},
    ]


def test_an_unknown_milestone_on_the_local_board_is_empty(tmp_path: Path) -> None:
    assert _adapter(tmp_path).milestone_issues("Iteration 9") == []


def test_the_local_board_answers_the_milestone_contract(tmp_path: Path) -> None:
    assert isinstance(_adapter(tmp_path), MilestoneBoard)
