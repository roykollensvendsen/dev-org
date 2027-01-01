"""The board's cards are built in one place and the next pick is chosen in one place (issue #2912).

These tests pin which ``Ready`` card is marked as the next to be picked, and
that the mark changes nothing on that card but its ``Now`` text.
"""

from __future__ import annotations

import ast
import dataclasses
import pathlib
from datetime import UTC, datetime, timedelta

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.model.board import board_states
from dev_org.model.board.board_states import Card, IssueFacts, build_cards

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
MARK = "next to be picked"


def _ready(number: str, priority: int, hold: str | None = None) -> IssueFacts:
    """One issue that is ready, with what holds it, if anything."""
    return IssueFacts(number=number, ready=True, priority=priority, hold=hold)


def _marked(*facts: IssueFacts) -> list[str]:
    """The numbers of the cards marked as next to be picked."""
    return [card.number for card in build_cards(facts, now=NOW) if MARK in card.now]


@pytest.mark.parametrize(
    ("facts", "marked"),
    [
        pytest.param([_ready("12", 2), _ready("11", 1), _ready("13", 1)], ["11"], id="first-in-order"),
        pytest.param(
            [_ready("12", 2), _ready("11", 1, "loop paused"), _ready("13", 3)], ["12"], id="held-passed-over"
        ),
        pytest.param([_ready("11", 1, "loop paused"), _ready("12", 2, "2 of 2 running")], [], id="all-held"),
        pytest.param(
            [IssueFacts(number="10", priority=0), _ready("11", 1, "loop paused")],
            [],
            id="waiting-never-marked",
        ),
        pytest.param([], [], id="no-cards"),
    ],
)
def test_only_the_first_ready_card_nothing_holds_is_marked(
    facts: list[IssueFacts], marked: list[str]
) -> None:
    """One free Ready card carries the mark, and none does when every Ready card is held."""
    assert _marked(*facts) == marked


def test_the_marked_card_differs_from_the_unmarked_one_only_in_its_now_text() -> None:
    """The same issue, first in line and second in line, gives cards equal in all but ``now``."""
    issue = dataclasses.replace(
        _ready("12", 2),
        ask_at=NOW - timedelta(hours=3),
        started_at=NOW - timedelta(hours=2),
        done_at=NOW - timedelta(hours=1),
    )
    marked = build_cards([issue], now=NOW)[0]
    unmarked = build_cards([_ready("11", 1), issue], now=NOW)[1]

    # A field left at its default would hide a copy that forgot it.
    names = [field.name for field in dataclasses.fields(Card)]
    left_out = [
        field.name for field in dataclasses.fields(Card) if getattr(unmarked, field.name) == field.default
    ]
    assert left_out == []
    assert [name for name in names if getattr(marked, name) != getattr(unmarked, name)] == ["now"]
    assert (unmarked.now, marked.now) == ("○ ready, priority 2", f"○ ready, priority 2, {MARK}")


def test_no_function_that_keeps_the_board_is_over_complexity_ten() -> None:
    """Building a card, choosing the next pick and ordering are separate, and none is tangled."""
    tree = ast.parse(pathlib.Path(board_states.__file__).read_text(encoding="utf-8"))
    functions = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]

    assert "build_cards" in {node.name for node in functions}
    assert [(node.name, complexity(node)) for node in functions if complexity(node) > 10] == []
