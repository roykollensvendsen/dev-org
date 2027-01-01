"""The parser names every fault once, in the order of the fault table (BOARD-R6)."""

from __future__ import annotations

from argparse import Namespace
from typing import TYPE_CHECKING

from dev_org.entries.commands import issue_check
from dev_org.model.slices.slice_parser import parse_body

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

#: Three faults, written in the reverse of the table's order: a dependency line
#: that is no item, a file line that is no path, and no reason at all.
THREE_FAULTS = """## Depends on

- soon

## Expected files

- shop/money.py
- not a path

## Acceptance criteria

- [ ] Every price has two decimals.
- [ ] A whole amount shows two zeros.
"""

#: One fault twice: two criteria with no text.
TWO_EMPTY_CRITERIA = """## Why

Prices show in three ways.

## Acceptance criteria

- [ ] Every price has two decimals.
- [ ]
- [ ]

## Expected files

- shop/money.py

## Depends on

- nothing
"""


def test_three_faults_come_in_the_order_of_the_table() -> None:
    """The table decides the order, not where each fault stands in the body."""
    found = [fault.code for fault in parse_body(THREE_FAULTS).faults]
    assert found == ["no_why", "bad_file", "no_depends"]


def test_the_same_fault_twice_is_named_once() -> None:
    """Two empty criteria give the one code that covers them, once."""
    found = [fault.code for fault in parse_body(TWO_EMPTY_CRITERIA).faults]
    assert found == ["no_criteria"]


def test_issue_check_prints_the_faults_in_the_parsers_order(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org issue-check --file`` prints one line for each fault, in the order the parser gives."""
    body_file = tmp_path / "body.md"
    body_file.write_text(THREE_FAULTS, encoding="utf-8")
    code = issue_check.issue_check(Namespace(path=str(body_file)))
    lines = [line.strip() for line in capsys.readouterr().out.splitlines()[1:]]
    printed = [line for line in lines if not line.startswith("note: ")]
    assert code == 1
    assert printed == [fault.words for fault in parse_body(THREE_FAULTS).faults]
    assert printed == ["does not say why", "a file line is not a path", "no Depends on list"]
