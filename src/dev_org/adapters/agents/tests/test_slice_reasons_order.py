"""The reasons an issue is held back keep their words and their order.

The loop that picks work and the readiness check both print the list from
``slice_reasons`` (BOARD-R10, BOARD-R13). These tests pin the whole list, so
the rules can be split into smaller functions without a reader noticing.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.adapters.agents.quality_python import complexity
from dev_org.model.board import board as board_module
from dev_org.model.board.board import BoardIssue, slice_reasons

#: A body that earns every fault the parser can report at once.
FAULTY_BODY = """Part of epic #11

## Why

## Why

## Expected files

- not a path

## Depends on

- #12
- #13
- #14
- #15
- #16
- #20
- #99
- the payment work
"""

READY_BODY = """## Why

A customer cannot see the total.

## Acceptance criteria

- [ ] 1. The basket shows a total.
- [ ] 2. The total follows a changed basket.

## Expected files

- shop/cart.py

## Depends on

- #16
"""

BODY_FAULTS = [
    "not exactly one type label (found none)",
    "not exactly one priority (found none)",
    "#11 is not an epic",
    "a section stands twice",
    "does not say why",
    "no acceptance criteria",
    "no list of files",
    "a file line is not a path",
    "no Depends on list",
    "#99 is not an issue here",
    "a circle of dependencies",
]

LATER_REASONS = [
    "edited by someone else",
    "it needs a human decision",
    "it must be split first",
    "waits for #12 to merge",
    "waits for #13, which cannot be read",
    "waits for #14, which was not found as an issue or pull request",
    "#15 closed, not done",
    (
        "experts/shop.md already holds 60 lines (the limit is 60): put the detail in the pull request "
        "or a design note, and leave at most one line in the expert pointing to it"
    ),
    "it already has an open PR",
    "a branch already exists for it",
]


def faulty_issue(*extra_labels: str) -> BoardIssue:
    """An issue held back in every way at once; its ``ready``, if any, is not the operator's."""
    return BoardIssue(
        external_id="20",
        title="Everything is wrong",
        labels=frozenset({"needs:human", "needs:split", *extra_labels}),
        body=FAULTY_BODY,
        dependencies={
            "12": "open",
            "13": "unreadable",
            "14": "not_found",
            "15": "not_planned",
            "16": "completed",
        },
        has_open_pr=True,
        has_branch=True,
        ready_by_operator=False,
        edited_by_other=True,
        expert_lines={"experts/shop.md": 60},
    )


def test_an_issue_with_every_fault_lists_its_reasons_in_the_same_order() -> None:
    """The full list, word for word, without ``ready`` and with a ``ready`` someone else set.

    The two reasons about ``ready`` can never stand together, so the same
    issue is read once for each.
    """
    unready = faulty_issue()
    assert slice_reasons(unready, [unready]) == [*BODY_FAULTS, "it is not labelled ready", *LATER_REASONS]
    untrusted = faulty_issue("ready")
    assert slice_reasons(untrusted, [untrusted]) == [
        *BODY_FAULTS,
        "ready set by someone else",
        *LATER_REASONS,
    ]


def test_an_epic_and_a_ready_issue_keep_their_short_answers() -> None:
    """An epic gives one reason however much else is wrong; a ready issue gives none."""
    epic = faulty_issue("type:epic")
    assert slice_reasons(epic, [epic]) == ["it is an epic, not a delivery"]
    ready = BoardIssue(
        external_id="21",
        title="Show the total",
        labels=frozenset({"type:delivery", "prio:1", "ready"}),
        body=READY_BODY,
        dependencies={"16": "completed"},
    )
    assert slice_reasons(ready, [ready]) == []


def test_the_board_rules_stay_in_small_steps() -> None:
    """No function of the board rules is over complexity 10, and none switches a limit off."""
    source = pathlib.Path(board_module.__file__).read_text(encoding="utf-8")
    functions = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)]
    assert "slice_reasons" in {node.name for node in functions}
    assert {node.name: complexity(node) for node in functions if complexity(node) > 10} == {}
    assert "noqa" not in source
