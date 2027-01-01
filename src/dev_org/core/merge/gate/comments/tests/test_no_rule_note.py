"""An issue that names no rule gets a note, and is never held back by it (issue #5626, BOARD-R44)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from tests.test_board_loop import make_loop, run_with

from dev_org import cli
from dev_org.core.merge.gate import comments
from dev_org.core.merge.gate.comments.tests.test_not_a_slice import FakeBoard
from dev_org.model.board.board import BoardIssue, read_slice, slice_reasons
from dev_org.model.slices.slice_parser import FAULT_ORDER, NOTE_CODES, parse_issue

if TYPE_CHECKING:
    from pathlib import Path

_WORDS = "names no rule it moves"
_LABELS = ("type:delivery", "prio:2", "ready")
_BODY = """## Why

Prices show in three ways.

{source}## Acceptance criteria

- [ ] Every price has two decimals.
- [ ] A whole amount shows two zeros.

## Expected files

- shop/money.py

## Depends on

- nothing
"""


def _body(source: str | None) -> str:
    """A well-formed body with these words under ``## Source``, or without the section."""
    return _BODY.format(source="" if source is None else f"## Source\n\n{source}\n\n")


@pytest.mark.parametrize(
    ("source", "codes"),
    [
        (None, ["long_title", "no_rule"]),
        ("", ["long_title", "no_rule"]),
        ("Seen in the cart on 30 Nov.", ["long_title", "no_rule"]),
        ("An example, BOARD-E5, and a decision, OD-BOARD-6, are no rules.", ["long_title", "no_rule"]),
        ("<!-- such as BOARD-R16 -->", ["long_title", "no_rule"]),
        ("There is No rule yet: in the middle of a line.", ["long_title", "no_rule"]),
        ("BOARD-R16", ["long_title"]),
        ("Seen in the cart.\nIt moves `GIT-R5` and BOARD-R6.", ["long_title"]),
        ("Seen in the cart.\nNo rule yet: a price has two decimals everywhere.", ["long_title"]),
    ],
)
def test_only_a_source_without_a_rule_gets_the_note(source: str | None, codes: list[str]) -> None:
    parsed = parse_issue(_body(source), title="x" * 61, labels=_LABELS)
    assert [note.code for note in parsed.notes] == codes
    assert [note.words for note in parsed.notes][1:] == [_WORDS] * (len(codes) - 1)
    assert parsed.is_slice


def test_the_parser_and_the_comments_agree_on_codes_and_notes() -> None:
    assert FAULT_ORDER[-1] == "no_rule"
    assert comments.FAULT_ORDER == FAULT_ORDER
    assert comments.NOTE_CODES == NOTE_CODES
    assert comments.FAULT_WORDS["no_rule"] == _WORDS


def test_issue_check_shows_the_note_and_exits_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = tmp_path / "body.md"
    file.write_text(_body(None), encoding="utf-8")
    assert cli.main(["issue-check", "--file", str(file)]) == 0
    shown = capsys.readouterr().out
    assert shown == f"dev-org issue-check: body.md follows the grammar\n  note: {_WORDS}\n"

    assert cli.main(["issue-check", "--file", str(file), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report == {"file": "body.md", "valid": True, "faults": [], "notes": [_WORDS]}


def test_a_ready_issue_with_only_the_note_is_picked_and_left_alone() -> None:
    issue = BoardIssue(external_id="13", title="Prices", labels=frozenset(_LABELS), body=_body(None))
    parsed = read_slice(issue, [issue])
    assert [note.code for note in parsed.notes] == ["no_rule"]
    assert slice_reasons(issue, [issue]) == []

    loop, recorded, sleeps = make_loop([issue])
    assert run_with(loop, sleeps, max_cycles=1) == 1
    assert recorded.started == ["13"]

    board = FakeBoard()
    board.seed(13, body=issue.body, labels=_LABELS)
    result = comments.maybe_write_not_a_slice(board, 13, [*parsed.faults, *parsed.notes])
    assert (result.posted, result.reason) == (False, "no_faults")
    assert board.writes == []
    assert board.issues[13]["labels"] == list(_LABELS)
