"""Epic progress: keep an epic's progress block true (BOARD-R32 to R35).

``dev_org.core.plan.spec.epic`` owns the epic's progress block: the bold
``<done> of <total> done`` line, the ``Last change`` sentence, and one box
per child in number order, kept only between the epic's two markers. It
writes the ``epic-done`` note once when the last child is done and never
closes or reopens an epic. These tests pin BOARD-R33, R34 and R35 with an
in-memory board behind the :class:``EpicBoard`` contract, in the same
way ``test_approve.py`` uses a recording double.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from dev_org.core.plan.spec.epic import (
    CAP,
    END_MARKER,
    EPIC_DONE,
    START_MARKER,
    Child,
    children_from,
    counts,
    decide_epic_update,
    insert_progress_block,
    last_change,
    marker_state,
    render_epic_done_comment,
    render_progress_block,
    render_progress_line,
)

NOW = datetime(2026, 12, 2, 9, 20, tzinfo=UTC)


def _child(number: int, title: str, *, done: bool = False) -> Child:
    """One child as it stands in an epic's progress block."""
    return Child(issue=number, title=title, done=done)


def test_count_done_total_and_open():
    children = [_child(11, "a", done=True), _child(12, "b"), _child(13, "c")]
    assert counts(children) == (1, 3, 2)


def test_progress_line_opens_with_done_of_total():
    line = render_progress_line(1, 6, open_count=5, when=NOW, change="#11 is done.")
    assert line.startswith("**1 of 6 done.**")


def test_progress_line_says_what_changed_before_last_change():
    line = render_progress_line(1, 6, open_count=5, when=NOW, change="#11 is done.")
    assert "Last change on 2 Dec at 09:20 UTC: #11 is done." in line


def test_progress_block_has_one_box_per_child_in_number_order():
    children = [
        _child(12, "An empty cart", done=False),
        _child(11, "The cart total", done=True),
    ]
    block = render_progress_block(children, when=NOW, change="done")
    boxes = [line for line in block.splitlines() if line.startswith("- [")]
    assert boxes == [
        "- [x] #11 The cart total",
        "- [ ] #12 An empty cart",
    ]


def test_over_cap_line_counts_open_and_names_the_cap():
    children = [_child(1, "c1", done=True)] + [_child(n, f"c{n}") for n in range(2, 11)]
    line = render_progress_line(1, 10, open_count=9, cap=CAP, when=NOW, change="#1 is done.")
    assert line.startswith("**1 of 10 done.** 9 open, over the cap of 8.")
    assert "Last change" in line
    # The block, and the view, say the same (BOARD-R34).
    block = render_progress_block(children, when=NOW, change="#1 is done.")
    assert "**1 of 10 done.** 9 open, over the cap of 8." in block


def test_all_done_line_reads_that_closing_is_the_operators():
    line = render_progress_line(6, 6, open_count=0, when=NOW, change="done", closing=True)
    assert line.startswith("**6 of 6 done.** Closing the epic is yours.")


def test_marker_state_ok_none_broken():
    ok = "a\n<!-- devorg:progress -->\nx\n<!-- /devorg:progress -->\nz"
    assert marker_state(ok) == "ok"
    assert marker_state("just text\n") == "none"
    assert marker_state("a<!-- devorg:progress -->b") == "broken"
    assert marker_state("a<!-- /devorg:progress -->b") == "broken"


def test_insert_block_with_no_markers_gets_them_at_the_end_once():
    body = "## Outcome\n\nA customer goes from a full cart to a paid order.\n"
    block = render_progress_block([], when=NOW, change="done")
    rewritten = insert_progress_block(body, block)
    assert START_MARKER in rewritten
    assert END_MARKER in rewritten
    # The operator's words sit unchanged above the first marker.
    assert "## Outcome" in rewritten.split(START_MARKER)[0]
    # Running again keeps one copy (written once).
    again = insert_progress_block(rewritten, block)
    assert again.count(START_MARKER) == 1
    assert again.count(END_MARKER) == 1


def test_insert_block_keeps_only_the_region_between_markers():
    body = "## Outcome\n\nx\n<!-- devorg:progress -->\nstale\n<!-- /devorg:progress -->\n## Done when\n- y\n"
    block = render_progress_block([_child(11, "c", done=True)], when=NOW, change="done")
    rewritten = insert_progress_block(body, block)
    between = rewritten.split(START_MARKER)[1].split(END_MARKER)[0]
    assert "stale" not in between
    assert "- [x] #11 c" in between
    assert "## Done when" in rewritten  # text dev-org did not write is kept


def test_children_are_issues_whose_first_line_names_the_epic():
    rows = [
        {"external_id": "11", "title": "cart", "body": "Part of epic #10\n## Why\n", "closed_as": None},
        # Names no epic: not a child, even with the number in the body.
        {"external_id": "16", "title": "export", "body": "## Why\nPart of epic #10\n", "closed_as": None},
        # Closed as not planned leaves the epic.
        {
            "external_id": "18",
            "title": "dropped",
            "body": "Part of epic #10\n## Why\n",
            "closed_as": "not_planned",
        },
    ]
    children = children_from(rows, epic=10)
    assert [child.issue for child in children] == [11]


def test_children_closed_as_completed_are_done():
    rows = [
        {"external_id": "11", "title": "cart", "body": "Part of epic #10\n", "closed_as": "completed"},
        {"external_id": "12", "title": "cart2", "body": "Part of epic #10\n", "closed_as": None},
    ]
    assert counts(children_from(rows, epic=10)) == (1, 2, 1)


def test_children_read_done_from_the_state_too():
    """A row with a closed state but no closed_as counts as done (BOARD-R33)."""
    rows = [
        {"external_id": "11", "title": "cart", "body": "Part of epic #10\n", "state": "Closed"},
        {"external_id": "12", "title": "cart2", "body": "Part of epic #10\n", "state": "Open"},
    ]
    assert counts(children_from(rows, epic=10)) == (1, 2, 1)


def test_epic_done_comment_says_all_slices_and_hands_closing_to_the_operator():
    comment = render_epic_done_comment(10, total=6)
    assert comment.startswith("**All 6 slices are done.** Closing epic #10 is yours.")
    assert comment.rstrip().endswith(f"<!-- devorg:{EPIC_DONE} -->")
    one = render_epic_done_comment(10, total=1)
    assert one.startswith("**The one slice is done.**")


class RecordingBoard:
    """An in-memory EpicBoard that records every write it is asked for."""

    def __init__(self, *, body: str) -> None:
        self.issues = {"10": {"body": body}}
        self.comments: dict[str, list[str]] = {"10": []}
        self.updated: list[dict[str, object]] = []
        self.posted: list[str] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        return dict(self.issues[external_id])

    def issue_comments(self, external_id: str) -> list[str]:
        return list(self.comments[external_id])

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.updated.append(fields)
        self.issues[external_id].update(fields)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.posted.append(body)
        self.comments[external_id].append(body)


def _rows(*done: int) -> list[dict[str, object]]:
    """Six children of epic #10, those named ``done`` marked completed."""
    titles = {
        11: "The cart total includes shipping",
        12: "An empty cart says so instead of showing a blank page",
        13: "Prices show two decimals everywhere",
        14: "Checkout keeps the cart when the connection drops",
        15: "Choose between card and invoice at checkout",
        17: "The order confirmation e-mail shows the delivery date",
    }
    return [
        {
            "external_id": str(number),
            "title": titles[number],
            "body": "Part of epic #10\n## Why\n",
            "closed_as": "completed" if number in done else None,
        }
        for number in titles
    ]


def test_decide_writes_the_block_within_10_seconds_of_a_change():
    board = RecordingBoard(body="## Outcome\n\nx\n")
    report = decide_epic_update(board, epic=10, rows=_rows(11), when=NOW)
    assert "progress 1 of 6" in report
    assert board.updated, "the progress block must be written when a child changed"
    body = board.issues["10"]["body"]
    assert "**1 of 6 done.**" in body


def test_decide_writes_the_epic_done_note_once_when_the_last_child_is_done():
    board = RecordingBoard(body="## Outcome\n\nx\n<!-- devorg:progress -->\nx\n<!-- /devorg:progress -->\n")
    first = decide_epic_update(board, epic=10, rows=_rows(11, 12, 13, 14, 15, 17), when=NOW)
    assert "wrote epic-done" in first
    assert board.posted, "the epic-done note was written once"
    assert board.posted[0].startswith("**All 6 slices are done.** Closing epic #10 is yours.")
    # The progress line reads that the closing is the operator's.
    second = decide_epic_update(board, epic=10, rows=_rows(11, 12, 13, 14, 15, 17), when=NOW)
    assert len(board.posted) == 1, "the note is written once, not again"
    assert "**6 of 6 done.** Closing the epic is yours." in board.issues["10"]["body"]
    assert "epic-done" not in second


def test_decide_never_closes_or_reopens_the_epic():
    board = RecordingBoard(body="## Outcome\n\nx\n")
    before = dict(board.issues["10"])
    decide_epic_update(board, epic=10, rows=_rows(11, 12, 13, 14, 15, 17), when=NOW)
    # The state key is never written: the epic stays as the board holds it.
    for fields in board.updated:
        assert "state" not in fields
    assert "closed_as" not in board.issues["10"]
    assert "state" not in board.issues["10"] or board.issues["10"]["state"] == before.get("state")


def test_decide_writes_nothing_when_only_one_marker_exists():
    board = RecordingBoard(body="## Outcome\n\nx\n<!-- devorg:progress -->\n")
    report = decide_epic_update(board, epic=10, rows=_rows(11), when=NOW)
    assert "broken" in report
    assert board.updated == [], "with one marker dev-org writes nothing (BOARD-R33)"


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ([_child(11, "a")], [_child(11, "a", done=True)], "#11 is done."),
        ([_child(11, "a")], [_child(11, "a"), _child(12, "b")], "#12 was added."),
        ([_child(11, "a", done=True)], [_child(11, "a")], "#11 was reopened."),
        ([_child(11, "a"), _child(12, "b")], [_child(12, "b")], "#11 left the epic."),
        ([_child(11, "a")], [_child(12, "b", done=True)], "#11 left the epic. #12 is done."),
        ([_child(11, "a")], [_child(11, "a")], ""),
        ([], [_child(11, "a"), _child(12, "b")], "#12 was added."),
        ([], [], ""),
    ],
)
def test_last_change_names_each_child_that_changed_since_the_block(
    before: list[Child], after: list[Child], expected: str
) -> None:
    body = insert_progress_block("## Outcome\n", render_progress_block(before, when=NOW, change="x"))
    assert last_change(body, after) == expected


def test_a_box_outside_the_block_is_not_taken_for_a_child():
    body = "- [x] #99 the operator's own list\n"
    body = insert_progress_block(body, render_progress_block([_child(11, "a")], when=NOW, change="x"))
    assert last_change(body, [_child(11, "a")]) == ""


def test_a_failed_block_write_is_tried_again_without_a_second_note(monkeypatch: pytest.MonkeyPatch) -> None:
    """The note goes first, so a lost block write leaves the change to be seen again (BOARD-R35)."""
    board = RecordingBoard(body="## Outcome\n")
    rows = _rows(11, 12, 13, 14, 15, 17)

    def lost(_external_id: str, _fields: dict[str, object]) -> None:
        msg = "github api PATCH -> 502"
        raise RuntimeError(msg)

    with monkeypatch.context() as patched:
        patched.setattr(board, "update_issue", lost)
        with pytest.raises(RuntimeError):
            decide_epic_update(board, epic=10, rows=rows, when=NOW)
    decide_epic_update(board, epic=10, rows=rows, when=NOW)
    assert len(board.posted) == 1
    assert "**6 of 6 done.**" in str(board.issues["10"]["body"])
