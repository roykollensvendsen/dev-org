"""An issue with more than one ``prio:`` label is a fault of its own (BOARD-R10, issue #6233).

Before, two priority labels shared the ``no_priority`` code with a missing
one. Now ``two_priorities`` stands right after it in the fault table, names
every priority label found, and keeps the loop from picking the issue.
"""

from __future__ import annotations

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.merge.gate import comments
from dev_org.model.board.board import BoardIssue, pick, slice_reasons
from dev_org.model.slices.slice_parser import FAULT_ORDER, parse_issue

BODY = """## Why

A customer cannot see the total.

## Acceptance criteria

- [ ] 1. The basket shows a total.
- [ ] 2. The total follows a changed basket.

## Expected files

- shop/cart.py

## Depends on

- nothing
"""

TWO = "more than one priority (found prio:1, prio:3)"


def _issue(number: str, *labels: str) -> BoardIssue:
    return BoardIssue(
        external_id=number, title=f"Issue {number}", labels=frozenset({"ready", *labels}), body=BODY
    )


def _faults(*labels: str) -> list[tuple[str, str]]:
    return [(fault.code, fault.words) for fault in parse_issue(BODY, labels=labels).faults]


def test_two_priority_labels_are_a_fault_with_a_code_of_its_own() -> None:
    assert _faults("type:delivery", "prio:3", "prio:1") == [("two_priorities", TWO)]
    assert FAULT_ORDER.index("two_priorities") == FAULT_ORDER.index("no_priority") + 1
    assert comments.FAULT_ORDER == FAULT_ORDER


def test_three_priority_labels_name_all_three() -> None:
    words = "more than one priority (found prio:1, prio:2, prio:3)"
    assert _faults("type:delivery", "prio:1", "prio:2", "prio:3") == [("two_priorities", words)]


def _one_look(board: list[BoardIssue]) -> tuple[BoardIssue | None, dict[str, str]]:
    """Run one look of the real board loop; return the pick and each skip reason by issue."""
    events: list[tuple[str, dict[str, object]]] = []
    loop = BoardLoop(fetch=lambda: board, deliver=lambda _chosen: None, on_event=lambda *e: events.append(e))
    chosen = loop.run_once()
    return chosen, {str(p["external_id"]): str(p["reason"]) for kind, p in events if kind == "loop.skipped"}


def test_the_loop_skips_it_and_the_reason_names_both_labels() -> None:
    two = _issue("1", "type:delivery", "prio:1", "prio:3")
    good = _issue("2", "type:delivery", "prio:2")
    assert pick([two, good]) == good
    chosen, skips = _one_look([two])
    assert chosen is None
    assert TWO in skips["1"]
    assert TWO in slice_reasons(two)


def test_one_priority_label_reads_as_before() -> None:
    assert _faults("type:delivery", "prio:2") == []
    assert _faults("type:delivery") == [("no_priority", "not exactly one priority (found none)")]
    assert _faults("type:epic") == []
    assert slice_reasons(_issue("3", "type:delivery", "prio:1")) == []
