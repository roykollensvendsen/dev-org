"""The ``Done`` column lists the newest closed issue on top (BOARD-R22).

The keeper repairs a stand-in board that holds the ``Done`` cards in the
wrong order, and the tests read the column back. Two issues that closed at
the same second stand lowest number first, so a second repair writes nothing.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

from dev_org.adapters.gateway.github.tests.test_board_repair import NOW, StandInBoard, keeper
from dev_org.model.board.board_states import IssueFacts


def closed(number: str, hours_ago: float) -> IssueFacts:
    """An issue its pull request closed, ``hours_ago`` hours before now."""
    return IssueFacts(
        number=number,
        closed=True,
        closed_by_merge=True,
        merged_pr=str(int(number) + 100),
        done_at=NOW - timedelta(hours=hours_ago),
    )


def done_column(board: StandInBoard) -> list[str]:
    """The issue numbers of the ``Done`` cards, top first."""
    return [card["number"] for card in board.cards if card["column"] == "Done"]


def done_board(*numbers: str) -> StandInBoard:
    """A board whose ``Done`` column holds these cards in this order."""
    return StandInBoard(cards=[{"number": number, "column": "Done", "now": ""} for number in numbers])


def test_a_repair_puts_the_newest_closed_issue_on_top_of_done() -> None:
    board = done_board("31", "32", "33")
    facts = [closed("31", hours_ago=5), closed("32", hours_ago=1), closed("33", hours_ago=3)]

    keeper(board).look(facts, now=NOW)

    assert done_column(board) == ["32", "33", "31"]


def test_issues_closed_at_the_same_second_stand_lowest_number_first_and_stay() -> None:
    board = done_board("44", "42", "43")
    later_in_the_second = replace(
        closed("44", hours_ago=2), done_at=NOW - timedelta(hours=2, milliseconds=-300)
    )
    facts = [later_in_the_second, closed("42", hours_ago=2), closed("43", hours_ago=1)]
    keeper(board).look(facts, now=NOW)
    board.writes.clear()

    second = keeper(board).look(facts, now=NOW)

    assert done_column(board) == ["43", "42", "44"]
    assert [repair for repair in second if repair.kind == "move"] == []
    assert not [write for write in board.writes if write[0] == "move"]
