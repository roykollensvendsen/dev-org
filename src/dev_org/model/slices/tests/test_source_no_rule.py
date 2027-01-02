"""A ``## Source`` that names no rule earns the note ``no_rule``, never a fault (issue #6853, BOARD-R44)."""

from __future__ import annotations

import json
from argparse import Namespace
from typing import TYPE_CHECKING

import pytest

from dev_org.entries.commands import issue_check
from dev_org.model.board.board import BoardIssue, slice_reasons
from dev_org.model.slices.slice_parser import parse_body, parse_issue

if TYPE_CHECKING:
    from pathlib import Path

_LABELS = ("type:delivery", "prio:2", "ready")
_WORDS = "names no rule it moves"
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
    """A well-formed body with these lines under ``## Source``, or with no such section."""
    return _BODY.format(source="" if source is None else f"## Source\n\n{source}\n\n")


def _note_codes(body: str) -> list[str]:
    """The codes of the notes the whole grammar gives this body."""
    return [note.code for note in parse_issue(body, labels=_LABELS).notes]


@pytest.mark.parametrize(
    "source",
    [
        "- BOARD-R44",
        "Seen in the cart. It moves `GIT-R5` and BOARD-R16.",
        "Seen in the cart.\nNo rule yet: a price always has two decimals.",
    ],
)
def test_a_source_naming_a_rule_or_a_proposal_gets_no_note(source: str) -> None:
    assert _note_codes(_body(source)) == []


@pytest.mark.parametrize(
    "source",
    [
        None,
        "",
        "Seen in the cart on 30 Nov.",
        "An example, BOARD-E5, and a decision, OD-BOARD-6, are no rules.",
        "There is No rule yet: in the middle of a line.",
    ],
)
def test_a_source_naming_no_rule_gets_the_note_once_and_stays_ready(source: str | None) -> None:
    body = _body(source)
    parsed = parse_issue(body, labels=_LABELS)
    assert [(note.code, note.words) for note in parsed.notes] == [("no_rule", _WORDS)]
    assert parsed.faults == ()
    assert parsed.is_slice
    issue = BoardIssue(external_id="13", title="Prices", labels=frozenset(_LABELS), body=body)
    assert slice_reasons(issue, [issue]) == []


def test_issue_check_exits_zero_when_the_only_finding_is_no_rule(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = tmp_path / "body.md"
    file.write_text(_body(None), encoding="utf-8")
    assert [note.code for note in parse_body(_body(None)).notes] == ["no_rule"]
    args = Namespace(repo="roykollensvendsen/dev-org", path=str(file), scan_all=False, json=True, issue=None)
    assert issue_check.issue_check(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report == {"file": "body.md", "valid": True, "faults": [], "notes": [_WORDS]}
