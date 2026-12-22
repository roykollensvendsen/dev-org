"""The reasons an issue is not pickable keep their words and order (t-GH-2857).

:func:`dev_org.core.board.slice_reasons` lists every reason an issue is not
a slice: a fault from the parser, a missing or mistrusted ``ready`` label, a
``needs:`` label, a body edited by someone else, an unfinished dependency, a
naming of a full expert file, an open pull request or an existing branch.
These tests pin the exact words of each label, edit, pull request and branch
reason, the dependency words they sit between, and the whole reading order
for an issue that breaks every rule that can apply at once. The order is
part of the contract because the loop, the audit and the refill read the
same list. An eighth test measures that no function in the module that
writes the list is over complexity 10, so the split that lowered it stays
low.
"""

from __future__ import annotations

import pathlib
from typing import TYPE_CHECKING, cast

from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.board import BoardIssue, slice_reasons
from dev_org.core.expert_room import EXPERT_LIMIT
from dev_org.core.quality import measure as quality

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: The repository root: the folder above this test file.
ROOT = pathlib.Path(__file__).parent.parent
#: The measured package, relative to the root.
SCOPE = "src/dev_org"

#: The body of a run-of-the-mill delivery, clean in every section.
_CLEAN_BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)

#: The reason a criterion names an expert already at the line limit (issue #2525).
FULL_EXPERT_REASON = (
    f"src/app.py already holds {EXPERT_LIMIT} lines (the limit is {EXPERT_LIMIT}): "
    "put the detail in the pull request or a design note, and leave at most one line "
    "in the expert pointing to it"
)


def base(**kwargs: object) -> BoardIssue:
    """One clean delivery with the given fields, ready by default.

    A ``labels`` kwarg replaces the defaults; a caller that omits it gets a
    ``type:delivery``, ``prio:1`` and ``ready`` issue that earns no reason.
    """
    labels = cast("Iterable[str]", kwargs.get("labels", ("type:delivery", "prio:1", "ready")))
    deps = cast("Mapping[str, str]", kwargs.get("dependencies", {}))
    merged = dict(deps)
    return BoardIssue(
        external_id="1",
        title="the issue",
        labels=frozenset(labels),
        has_open_pr=bool(kwargs.get("has_open_pr", False)),
        has_branch=bool(kwargs.get("has_branch", False)),
        body=str(kwargs.get("body", _CLEAN_BODY)),
        dependencies=merged,
        ready_by_operator=bool(kwargs.get("ready_by_operator", True)),
        edited_by_other=bool(kwargs.get("edited_by_other", False)),
        expert_lines=cast("Mapping[str, int]", kwargs.get("expert_lines", {})),
    )


def one_label_reason(labels: tuple[str, ...]) -> str:
    """The single reason a delivery with only ``labels`` changed earns."""
    (reason,) = slice_reasons(base(labels=labels), [])
    return reason


def test_a_ready_delivery_earns_no_reasons() -> None:
    """Every rule met, no reason returned: the issue is a slice."""
    assert slice_reasons(base(), []) == []


def test_a_missing_ready_label_reads_it_is_not_labelled_ready() -> None:
    assert one_label_reason(("type:delivery", "prio:1")) == "it is not labelled ready"


def test_a_ready_label_not_from_the_operator_reads_ready_set_by_someone_else() -> None:
    (reason,) = slice_reasons(base(labels=("type:delivery", "prio:1", "ready"), ready_by_operator=False), [])
    assert reason == "ready set by someone else"


def test_a_need_for_a_human_reads_it_needs_a_human_decision() -> None:
    assert one_label_reason(("type:delivery", "prio:1", "ready", "needs:human")) == (
        "it needs a human decision"
    )


def test_a_need_to_split_reads_it_must_be_split_first() -> None:
    assert one_label_reason(("type:delivery", "prio:1", "ready", "needs:split")) == ("it must be split first")


def test_a_body_edited_by_another_reads_edited_by_someone_else() -> None:
    (reason,) = slice_reasons(base(edited_by_other=True), [])
    assert reason == "edited by someone else"


def test_an_open_pull_request_reads_it_already_has_an_open_pr() -> None:
    (reason,) = slice_reasons(base(has_open_pr=True), [])
    assert reason == "it already has an open PR"


def test_an_existing_branch_reads_a_branch_already_exists_for_it() -> None:
    (reason,) = slice_reasons(base(has_branch=True), [])
    assert reason == "a branch already exists for it"


def test_an_unfinished_dependency_names_the_number_that_holds_the_issue() -> None:
    issue = base(dependencies={"7": "open"}, body=_CLEAN_BODY.replace("- nothing\n", "- #7 Dep\n"))
    (reason,) = slice_reasons(issue, [issue])
    assert reason == "waits for #7 to merge"


def test_a_full_expert_reads_its_path_and_limit() -> None:
    (reason,) = slice_reasons(base(expert_lines={"src/app.py": EXPERT_LIMIT}), [])
    assert reason == FULL_EXPERT_REASON


def test_an_issue_breaking_every_applicable_rule_is_reasoned_in_reading_order() -> None:
    """One issue that breaks every non-epic rule at once; the reasons keep their order.

    The body's ``## Depends on`` names issue #7 (open), and the list is read
    after the labels and edit but before the expert, pull request and branch
    entries, exactly as the loop reads it.
    """
    issue = BoardIssue(
        external_id="1",
        title="the issue",
        labels=frozenset({"type:delivery", "prio:1", "needs:human", "needs:split"}),
        has_open_pr=True,
        has_branch=True,
        body=(
            "## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
            "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- #7 Dep\n"
        ),
        dependencies={"7": "open"},
        ready_by_operator=False,
        edited_by_other=True,
        expert_lines={"src/app.py": EXPERT_LIMIT},
    )
    assert slice_reasons(issue, [issue]) == [
        "does not say why",
        "it is not labelled ready",
        "edited by someone else",
        "it needs a human decision",
        "it must be split first",
        "waits for #7 to merge",
        FULL_EXPERT_REASON,
        "it already has an open PR",
        "a branch already exists for it",
    ]


def test_no_function_in_the_board_module_is_over_complexity_ten() -> None:
    """The split left no function over 10 in the module that writes the reasons.

    Measured the way the quality ratchet counts: every ``and``, ``or``,
    conditional expression and comprehension adds one, so this is stricter
    than ruff. The module record names the functions that would stay over.
    """
    doc = quality.measure(ROOT / SCOPE, adapter=PythonAdapter())
    board = next(m for m in doc["modules"] if m["module"] == "core.board")
    assert board["over_10"] == 0, board["complex"]["over_10"]
    assert board["complex"]["over_10"] == []
