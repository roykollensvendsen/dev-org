"""An issue carries one ``type:`` label, and a delivery one ``prio:`` label (BOARD-R10).

Without exactly one type label an issue cannot be told apart from an epic;
without exactly one priority it has no place in the pick order (BOARD-R15).
Both are faults that name the labels found, the loop never picks such an
issue, and ``dev-org ready-check`` prints them in the order of the fault table.
"""

from __future__ import annotations

import argparse

import pytest

from dev_org.entries.commands import ready_check as ready_check_module
from dev_org.model.board.board import BoardIssue, pick
from dev_org.model.slices.slice_parser import parse_issue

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


def _faults(labels: tuple[str, ...]) -> list[tuple[str, str]]:
    return [(fault.code, fault.words) for fault in parse_issue(BODY, labels=labels).faults]


def _issue(number: str, *labels: str) -> BoardIssue:
    return BoardIssue(
        external_id=number, title=f"Issue {number}", labels=frozenset({"ready", *labels}), body=BODY
    )


@pytest.mark.parametrize(
    ("labels", "words"),
    [
        (("prio:1",), "not exactly one type label (found none)"),
        (
            ("type:delivery", "type:epic", "prio:1"),
            "not exactly one type label (found type:delivery, type:epic)",
        ),
    ],
)
def test_a_wrong_count_of_type_labels_is_a_fault_naming_them(labels: tuple[str, ...], words: str) -> None:
    assert _faults(labels) == [("no_type", words)]


@pytest.mark.parametrize(
    ("labels", "fault"),
    [
        (("type:delivery",), ("no_priority", "not exactly one priority (found none)")),
        (
            ("type:delivery", "prio:3", "prio:1"),
            ("two_priorities", "more than one priority (found prio:1, prio:3)"),
        ),
    ],
)
def test_a_wrong_count_of_priority_labels_is_a_fault_naming_them(
    labels: tuple[str, ...], fault: tuple[str, str]
) -> None:
    assert _faults(labels) == [fault]


def test_one_type_and_one_priority_is_no_fault_and_an_epic_needs_no_priority() -> None:
    assert _faults(("type:delivery", "prio:2")) == []
    assert _faults(("type:epic",)) == []


def test_the_loop_never_picks_an_issue_without_exactly_one_priority() -> None:
    two = _issue("1", "type:delivery", "prio:1", "prio:2")
    none = _issue("2", "type:delivery")
    good = _issue("3", "type:delivery", "prio:3")
    assert pick([two, none, good]) == good
    assert pick([two, none]) is None


def test_ready_check_prints_both_label_faults_in_fault_table_order(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    issue = _issue("7", "type:delivery", "type:epic", "prio:1", "prio:2")
    monkeypatch.setattr(ready_check_module, "_read_one_issue", lambda _repo, _number: issue)
    monkeypatch.setattr(ready_check_module, "_read_peers", lambda _repo, _number: [])
    code = ready_check_module.ready_check(argparse.Namespace(issue="7", repo="owner/repo", json=False))
    lines = capsys.readouterr().out.splitlines()
    assert code == 1
    assert lines[1:3] == [
        "  not exactly one type label (found type:delivery, type:epic)",
        "  more than one priority (found prio:1, prio:2)",
    ]
