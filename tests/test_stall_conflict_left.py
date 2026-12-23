"""A ready pull request left in conflict with main is named (issue #2763, epic #1605).

Each test runs the loop's own merge pass with the real GitHub adapter, as the
tests of unfinished checks do; only GitHub's answers are stand-ins.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from tests import test_stall_unfinished_checks as shared

from dev_org.core.board import pick, slice_reasons
from dev_org.core.merge.conflict_give_up import DELIVERY_LIMIT, RETURN_LIMIT
from dev_org.core.slice_parser import parse_slice
from dev_org.core.stall.watch import CONFLICT_LEFT_LIMIT as LIMIT
from dev_org.follow import needs

if TYPE_CHECKING:
    from collections.abc import Mapping

RULE = "conflict-left"

#: The live merge pass with its key, clock and memory files in the test's hands.
loop = shared.loop


@dataclass
class ConflictHub(shared.Hub):
    """GitHub with one ready pull request whose checks passed before main moved into its way."""

    checks: dict[str, str] | None = field(default_factory=lambda: dict(shared.DONE))
    state: str = "dirty"

    def pull(self) -> dict[str, object]:
        """The pull request with GitHub's word on whether it conflicts."""
        return {**super().pull(), "mergeable_state": self.state}


@pytest.fixture
def conflicted(loop: shared.Loop, monkeypatch: pytest.MonkeyPatch) -> shared.Loop:
    """The merge pass over a GitHub whose one pull request conflicts with main.

    The trial rebase that finds the conflicting lines clones the repository, so its answer is a stand-in.
    """
    loop.hub = loop.adapter.hub = ConflictHub()
    monkeypatch.setattr(loop.adapter, "conflict_hunks", lambda *, pr: [f"src/a.py @@ PR #{pr}"])
    return loop


def _written(loop: shared.Loop, event: str) -> list[Mapping[str, object]]:
    """The records of one kind this rule wrote."""
    return [facts for name, facts in loop.events if name == event and facts["rule"] == RULE]


def _ages(loop: shared.Loop) -> list[int]:
    """How long each named conflict had lasted, in minutes."""
    return [int(str(facts["age_seconds"])) // 60 for facts in _written(loop, "flow.stalled")]


def test_a_conflict_left_past_the_limit_is_named_once(conflicted: shared.Loop) -> None:
    """Nothing before two hours, then one record with the pull request, however long it lasts."""
    conflicted.at(0)
    conflicted.at(119)
    assert _ages(conflicted) == []
    conflicted.at(121)
    conflicted.at(240)
    (stall,) = _written(conflicted, "flow.stalled")
    assert (stall["subject"], stall["age_seconds"]) == ("PR #7", 121 * 60)


def test_the_replayed_pr_3255_conflict_is_not_named_while_the_merge_pass_still_works_it(
    conflicted: shared.Loop,
) -> None:
    """Issue #3271: PR #3255 was named at 60 minutes while its engine still had the conflict.

    The merge pass sends a conflict back up to three times, half an hour apart,
    then closes the PR; the watch now waits past that before it names a stall.
    """
    for minutes in (0, 30, 60, 61, 90):
        conflicted.at(minutes)
    assert _ages(conflicted) == []
    assert LIMIT > RETURN_LIMIT * DELIVERY_LIMIT


@pytest.mark.parametrize(
    "hub",
    [{"draft": True}, {"labels": ("needs:human",)}, {"paths": ("dev-org-specification.md",)}],
    ids=["draft", "held", "protected"],
)
def test_a_draft_or_held_pull_request_is_not_named(conflicted: shared.Loop, hub: dict[str, object]) -> None:
    """None is named after three hours; the same one is, once nothing excuses it."""
    for minutes in (0, 90, 180):
        conflicted.at(minutes, **hub)
    assert _ages(conflicted) == []
    conflicted.at(200, **vars(ConflictHub()))
    conflicted.at(321)
    assert _ages(conflicted) == [121]


def test_a_conflict_gone_before_the_limit_is_not_named(conflicted: shared.Loop) -> None:
    """A conflict that ends in time leaves no record, and a later one gets its own wait."""
    conflicted.at(0)
    conflicted.at(110, state="blocked")
    conflicted.at(115, state="dirty")
    conflicted.at(220)
    assert _ages(conflicted) == []
    assert _written(conflicted, "flow.unstalled") == []


def test_the_stall_ends_with_the_conflict_and_a_new_commit_restarts_the_wait(
    conflicted: shared.Loop,
) -> None:
    """A second commit gets its own wait; once the conflict is gone the stall closes, once."""
    conflicted.at(0)
    conflicted.at(110, head="second")
    conflicted.at(220)
    assert _ages(conflicted) == []
    conflicted.at(231)
    assert _ages(conflicted) == [121]
    assert _written(conflicted, "flow.unstalled") == []
    conflicted.at(240, state="blocked")
    conflicted.at(245)
    assert _written(conflicted, "flow.unstalled") == [{"rule": RULE, "subject": "PR #7"}]


def test_an_unknown_merge_state_neither_ends_the_stall_nor_restarts_the_wait(conflicted: shared.Loop) -> None:
    """GitHub forgets the merge state when main moves; the watch keeps what it remembers."""
    conflicted.at(0)
    conflicted.at(30, state="unknown")
    conflicted.at(121, state="dirty")
    conflicted.at(123, state="unknown")
    conflicted.at(125, state="dirty")
    assert _ages(conflicted) == [121]
    assert _written(conflicted, "flow.unstalled") == []


def test_needs_you_says_it_plainly_and_the_lesson_can_be_taken(conflicted: shared.Loop) -> None:
    """The row has no rule name in it, and the loop's own ready-check and pick accept the lesson."""
    conflicted.at(0)
    conflicted.at(121)
    stalls = needs.read_open_stalls(shared.START + timedelta(minutes=130))
    rows = needs.stall_rows(stalls, project="dev-org")
    assert rows == [("dev-org", "PR #7", "stalled: left in conflict with main", 130)]
    (issue,) = [filed for filed in conflicted.adapter.filed if RULE in filed.title]
    files = parse_slice(issue.body).expected_files
    assert files
    assert [path for path in files if not (shared.ROOT / path).is_file()] == []
    assert slice_reasons(issue, [issue]) == []
    assert pick([issue]) == issue
