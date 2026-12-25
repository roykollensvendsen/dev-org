"""Which newer issues repeat an older one under the same epic (issue #4083)."""

from __future__ import annotations

from dataclasses import replace

from dev_org.core.board import BoardIssue
from dev_org.core.repeated_issue import Repeat, repeats, same_title

#: The four "Needs you" issues of 25 December 2026, with their own epic lines.
NEEDS_YOU = [
    BoardIssue(
        "3642",
        "Needs you lists an idle spell only the owner can lift",
        body="Part of epic #3611, step 4 of its plan.",
    ),
    BoardIssue("3727", "Needs you shows an idle spell waiting on the owner", body="Epic #3611 step 4"),
    BoardIssue("3956", "Needs you shows an idle spell that waits on the owner", body="Epic #3611, part 4"),
    BoardIssue("4001", "Needs you shows an idle spell only the owner can lift", body="Step 4 of epic #3611"),
]
#: Two different reliefs of the flow watch under one epic.
RELIEFS = (
    "The flow watch names the item blocking most issues",
    "The flow watch marks a blocking prerequisite ready",
)


def test_the_oldest_needs_you_issue_is_kept_and_the_newer_ones_closed() -> None:
    assert repeats(NEEDS_YOU) == [Repeat("3727", "3642"), Repeat("3956", "3642"), Repeat("4001", "3642")]


def test_an_issue_held_by_work_or_a_person_is_never_closed() -> None:
    held = [
        NEEDS_YOU[0],
        replace(NEEDS_YOU[1], has_open_pr=True),
        replace(NEEDS_YOU[2], labels=frozenset({"needs:human"})),
        NEEDS_YOU[3],
    ]
    assert repeats(held, running={"4001"}) == []


def test_the_same_title_under_another_epic_is_no_repeat() -> None:
    other = replace(NEEDS_YOU[3], body="Part of epic #3322.")
    assert repeats([NEEDS_YOU[0], other]) == []


def test_two_different_reliefs_of_the_flow_watch_are_no_repeat() -> None:
    assert not same_title(*RELIEFS)
