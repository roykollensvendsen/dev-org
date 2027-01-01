"""``Ready`` and ``Waiting`` stand in the loop's pick order (BOARD-R22, BOARD-R15).

One fixture of open issues feeds both sides: the loop's selection picks from
it, and the keeper repairs a stand-in board whose cards were shuffled. The
card's priority comes from the issue's ``prio:`` label, and a ready card is
held by the very reason the selection gives when it passes the issue by, so
the board and the loop cannot read the fixture differently.
"""

from __future__ import annotations

from dev_org.adapters.gateway.github.tests.test_board_repair import NOW, StandInBoard, keeper
from dev_org.model.board.board import BoardIssue, pick
from dev_org.model.board.board_states import IssueFacts
from dev_org.model.names.labels import priority_label

#: The file a delivery already in flight holds, so a ready issue naming it is held.
HELD_FILE = "src/held.py"

#: Ready issues: (number, priority band, the file its delivery expects).
READY = (("21", 2, "src/a.py"), ("17", 3, "src/b.py"), ("25", 1, "src/c.py"), ("9", 2, "src/d.py"))
#: The ready issue of the top band that shares a file with the running delivery.
HELD = ("24", 1, HELD_FILE)
#: Issues not marked ready: (number, priority band).
WAITING = (("40", 3), ("33", 1), ("8", 2), ("12", 1))


def _body(expected_file: str) -> str:
    return (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
        f"## Expected files\n\n- {expected_file}\n\n## Depends on\n\n- nothing\n"
    )


def _issue(number: str, band: int, expected_file: str, *, is_ready: bool) -> BoardIssue:
    labels = {"type:delivery", f"prio:{band}"} | ({"ready"} if is_ready else set())
    return BoardIssue(
        external_id=number, title=f"issue {number}", labels=frozenset(labels), body=_body(expected_file)
    )


def open_issues() -> list[BoardIssue]:
    """The fixture: ready issues of mixed bands and numbers, one held, and waiting ones."""
    ready = [_issue(n, band, path, is_ready=True) for n, band, path in (*READY, HELD)]
    waiting = [_issue(n, band, f"src/w{n}.py", is_ready=False) for n, band in WAITING]
    return ready + waiting


def loop_pick(issues: list[BoardIssue]) -> tuple[BoardIssue | None, dict[str, str]]:
    """One look of the loop's selection, and the reason it passed each issue by."""
    holds: dict[str, str] = {}

    def held(issue: BoardIssue, reason: str) -> None:
        holds.setdefault(issue.external_id, reason)

    chosen = pick(issues, running_files=[frozenset({HELD_FILE})], on_skip=held)
    return chosen, holds


def facts_of(issue: BoardIssue, holds: dict[str, str]) -> IssueFacts:
    """The keeper's facts for one issue: its ``prio:`` band and what holds it."""
    label = priority_label(issue.labels)
    return IssueFacts(
        number=issue.external_id,
        ready="ready" in issue.labels,
        wait_reason=None if "ready" in issue.labels else "it is not labelled ready",
        priority=int(label.removeprefix("prio:")) if label is not None else None,
        hold=holds.get(issue.external_id),
    )


def shuffled_board(issues: list[BoardIssue]) -> StandInBoard:
    """A board holding every card in its right column, in the reverse of fixture order."""
    cards = [
        {"number": issue.external_id, "column": "Ready" if "ready" in issue.labels else "Waiting", "now": ""}
        for issue in reversed(issues)
    ]
    return StandInBoard(cards=cards)


def repaired_board() -> tuple[StandInBoard, BoardIssue | None]:
    """The shuffled board after one repair, and the issue the loop picks from the same fixture."""
    issues = open_issues()
    chosen, holds = loop_pick(issues)
    board = shuffled_board(issues)
    keeper(board).look([facts_of(issue, holds) for issue in issues], now=NOW)
    return board, chosen


def column(board: StandInBoard, name: str) -> list[str]:
    """The issue numbers of one column's cards, top first."""
    return [card["number"] for card in board.cards if card["column"] == name]


def test_a_repair_orders_ready_by_priority_then_issue_number() -> None:
    board, _ = repaired_board()

    assert column(board, "Ready") == ["24", "25", "9", "21", "17"]


def test_the_top_ready_card_nothing_holds_is_the_loops_pick() -> None:
    board, chosen = repaired_board()
    ready = [card for card in board.cards if card["column"] == "Ready"]
    top_free = next(card for card in ready if "next to be picked" in card["now"])

    assert chosen is not None
    assert chosen.external_id == "25"
    assert top_free["number"] == chosen.external_id
    assert "#24" not in top_free["now"]
    assert ready[0]["number"] == "24"
    assert "next to be picked" not in ready[0]["now"]


def test_a_repair_orders_waiting_by_priority_then_issue_number() -> None:
    board, _ = repaired_board()

    assert column(board, "Waiting") == ["12", "33", "8", "40"]
