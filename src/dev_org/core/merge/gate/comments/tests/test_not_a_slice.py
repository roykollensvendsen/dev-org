"""The ``not-a-slice`` note: what is not a slice, and what to mend.

When the operator marks an issue ready whose body carries a fault,
dev-org writes one note (BOARD-R40): the bold first line, one bullet
per fault in BOARD-R6's order, the part of the template the first
fault concerns written as it should be, and a hidden last line
carrying the codes -- and a new one only when the codes differ from
the newest such line. These tests drive that note against an
in-memory board, in the shape of BOARD-E13.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

import pytest

from dev_org.core.merge.gate.comments import (
    CommentFormatError,
    FaultInput,
    maybe_write_not_a_slice,
    not_a_slice_codes,
    render_not_a_slice_comment,
)


class FakeBoard:
    """An in-memory comment board recording every write."""

    def __init__(self) -> None:
        """An empty board; tests seed it through ``seed``."""
        self.issues: dict[int, dict[str, object]] = {}
        self.comments: dict[int, list[str]] = {}
        self.writes: list[str] = []

    def seed(self, number: int, *, body: str = "", labels: tuple[str, ...] = ()) -> None:
        """Put one issue on the board."""
        self.issues[number] = {
            "external_id": str(number),
            "title": f"Issue {number}",
            "body": body,
            "labels": list(labels),
        }
        self.comments.setdefault(number, [])

    def read_issue(self, external_id: str) -> dict[str, object]:
        row = dict(self.issues[int(external_id)])
        row["labels"] = list(cast("list[str]", row["labels"]))
        return row

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.writes.append(f"update #{external_id}")
        self.issues[int(external_id)].update(fields)

    def issue_comments(self, external_id: str) -> list[str]:
        return list(self.comments.get(int(external_id), []))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.writes.append(f"comment #{external_id}")
        self.comments.setdefault(int(external_id), []).append(body)

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Record a label addition (the note itself adds none)."""
        self.writes.append(f"label+ {label} #{external_id}")
        labels = self.issues[int(external_id)]["labels"]
        if isinstance(labels, list) and label not in labels:
            labels.append(label)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Record a label removal (the note itself removes none)."""
        self.writes.append(f"label- {label} #{external_id}")
        labels = self.issues[int(external_id)]["labels"]
        if isinstance(labels, list) and label in labels:
            labels.remove(label)


def fault(code: str, words: str) -> SimpleNamespace:
    """One parser fault as the note reads it: a code and its words."""
    return SimpleNamespace(code=code, words=words)


NO_FILES_BODY = """## Why

The confirmation e-mail shows the delivery date.

## Acceptance criteria

- [ ] The e-mail shows the delivery date.

## Expected files

`shop/mail.py`, the confirmation template and a test.

## Depends on

- nothing
"""

E13_HEAD = """**Not started.** #17 is marked ready, but it is not a slice:
- no list of files

Under `## Expected files` it has one line of prose, not one path on each line:
"`shop/mail.py`, the confirmation template and a test."
Written like this, the loop picks #17 at its next look:

    ## Expected files
    - shop/mail.py

Add one line for each further file.

<!-- devorg:not-a-slice no_files -->
"""


def test_the_note_takes_the_shape_of_board_e13() -> None:
    """BOARD-E13's shape, with the paths the body itself names in the block."""
    board = FakeBoard()
    board.seed(17, body=NO_FILES_BODY, labels=("type:delivery", "prio:3", "ready"))
    result = maybe_write_not_a_slice(board, 17, [fault("no_files", "no list of files")])
    assert result.posted
    assert board.comments[17] == [E13_HEAD]
    assert not_a_slice_codes(board.comments[17][0]) == ("no_files",)
    assert all(len(line) <= 80 for line in E13_HEAD.splitlines())


def test_faults_stand_in_board_r6_order_and_the_codes_ride_along() -> None:
    faults: list[FaultInput] = [
        fault("bad_file", "a file line is not a path"),
        fault("no_files", "no list of files"),
        {"code": "no_priority", "words": "not exactly one priority"},
    ]
    body = render_not_a_slice_comment(17, faults, body=NO_FILES_BODY)
    bullets = [line for line in body.splitlines() if line.startswith("- ")]
    assert bullets == [
        "- not exactly one priority",
        "- no list of files",
        "- a file line is not a path",
    ]
    assert body.rstrip().endswith("<!-- devorg:not-a-slice no_priority no_files bad_file -->")
    # The guidance concerns the first fault in that order: the labels.
    assert "    prio:2" in body.splitlines()
    assert "## Expected files` section with one path" not in body


def test_a_new_note_only_when_the_codes_differ_from_the_newest() -> None:
    board = FakeBoard()
    board.seed(17, body=NO_FILES_BODY, labels=("type:delivery", "prio:3", "ready"))
    first = [fault("no_files", "no list of files")]
    assert maybe_write_not_a_slice(board, 17, first).posted
    again = maybe_write_not_a_slice(board, 17, first)
    assert not again.posted
    assert again.reason == "unchanged"
    assert len(board.comments[17]) == 1

    more = [*first, fault("bad_file", "a file line is not a path")]
    assert maybe_write_not_a_slice(board, 17, more).posted
    assert len(board.comments[17]) == 2
    assert not_a_slice_codes(board.comments[17][1]) == ("no_files", "bad_file")
    # And the newest line is the yardstick now, in either direction.
    assert not maybe_write_not_a_slice(board, 17, more).posted
    assert maybe_write_not_a_slice(board, 17, first).posted
    assert len(board.comments[17]) == 3


def test_no_note_until_the_operator_marks_it_ready() -> None:
    board = FakeBoard()
    board.seed(17, body=NO_FILES_BODY, labels=("type:delivery", "prio:3"))
    result = maybe_write_not_a_slice(board, 17, [fault("no_files", "no list of files")])
    assert not result.posted
    assert result.reason == "not_ready"
    assert board.comments[17] == []
    assert board.writes == []

    labels = board.issues[17]["labels"]
    assert isinstance(labels, list)
    labels.append("ready")
    assert maybe_write_not_a_slice(board, 17, [fault("no_files", "no list of files")]).posted


def test_no_note_for_an_epic_or_for_notes_only() -> None:
    board = FakeBoard()
    board.seed(10, body=NO_FILES_BODY, labels=("type:epic", "ready"))
    epic = maybe_write_not_a_slice(board, 10, [fault("no_files", "no list of files")])
    assert not epic.posted
    assert epic.reason == "epic"

    board.seed(17, body=NO_FILES_BODY, labels=("type:delivery", "prio:3", "ready"))
    for note in (fault("long_title", "title over 60 characters"), fault("no_rule", "names no rule it moves")):
        notes_only = maybe_write_not_a_slice(board, 17, [note])
        assert not notes_only.posted
        assert notes_only.reason == "no_faults"
    assert board.comments[17] == []


@pytest.mark.parametrize(
    ("code", "words", "body", "expected_line"),
    [
        ("no_type", "not exactly one type label", "", "    type:delivery"),
        ("no_priority", "not exactly one priority", "", "    prio:1"),
        ("no_why", "does not say why", "", "    ## Why"),
        (
            "no_criteria",
            "no acceptance criteria",
            "",
            "    - [ ] <one criterion someone can check>",
        ),
        ("no_depends", "no Depends on list", "", "    - nothing"),
        (
            "bad_epic",
            "#99 is not an epic",
            "Part of epic #99\n\n## Why\n\nText.\n",
            "    Part of epic #<number>",
        ),
        ("twice", "a section stands twice", "", "Keep one copy of each heading."),
        (
            "bad_depends",
            "#99 is not an issue here",
            "## Depends on\n\n- #99 Missing\n",
            "    - #99",
        ),
        (
            "circle",
            "a circle of dependencies",
            "## Depends on\n\n- #17 Itself\n",
            "    - #17",
        ),
    ],
)
def test_the_first_faults_template_part_is_written_as_it_should_be(
    code: str, words: str, body: str, expected_line: str
) -> None:
    """The first fault's template part stands written as it should be."""
    note = render_not_a_slice_comment(17, [fault(code, words)], body=body)
    lines = note.splitlines()
    assert expected_line in lines
    assert lines[0] == "**Not started.** #17 is marked ready, but it is not a slice:"
    assert f"- {words}" in lines
    assert lines[-1] == f"<!-- devorg:not-a-slice {code} -->"
    assert all(len(line) <= 80 for line in lines)


def test_an_unknown_fault_code_is_refused() -> None:
    with pytest.raises(CommentFormatError, match="unknown fault code"):
        render_not_a_slice_comment(17, [fault("celebrated", "too merry")], body="")


def test_a_note_without_any_fault_is_refused() -> None:
    with pytest.raises(CommentFormatError, match="at least one fault"):
        render_not_a_slice_comment(17, [], body="")
