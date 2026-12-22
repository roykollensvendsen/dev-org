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
from dev_org.core.slice_parser import parse_slice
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


def test_a_conflict_left_past_the_hour_is_named_once(conflicted: shared.Loop) -> None:
    """Nothing before the hour, then one record with the pull request, however long it lasts."""
    conflicted.at(0)
    conflicted.at(59)
    assert _ages(conflicted) == []
    conflicted.at(61)
    conflicted.at(180)
    (stall,) = _written(conflicted, "flow.stalled")
    assert (stall["subject"], stall["age_seconds"]) == ("PR #7", 61 * 60)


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
    conflicted.at(261)
    assert _ages(conflicted) == [61]


def test_a_conflict_gone_before_the_hour_is_not_named(conflicted: shared.Loop) -> None:
    """A conflict that ends in time leaves no record, and a later one gets its own hour."""
    conflicted.at(0)
    conflicted.at(50, state="blocked")
    conflicted.at(55, state="dirty")
    conflicted.at(100)
    assert _ages(conflicted) == []
    assert _written(conflicted, "flow.unstalled") == []


def test_the_stall_ends_with_the_conflict_and_a_new_commit_restarts_the_wait(
    conflicted: shared.Loop,
) -> None:
    """A second commit gets its own hour; once the conflict is gone the stall closes, once."""
    conflicted.at(0)
    conflicted.at(50, head="second")
    conflicted.at(100)
    assert _ages(conflicted) == []
    conflicted.at(111)
    assert _ages(conflicted) == [61]
    assert _written(conflicted, "flow.unstalled") == []
    conflicted.at(120, state="blocked")
    conflicted.at(125)
    assert _written(conflicted, "flow.unstalled") == [{"rule": RULE, "subject": "PR #7"}]


def test_an_unknown_merge_state_neither_ends_the_stall_nor_restarts_the_wait(conflicted: shared.Loop) -> None:
    """GitHub forgets the merge state when main moves; the watch keeps what it remembers."""
    conflicted.at(0)
    conflicted.at(30, state="unknown")
    conflicted.at(61, state="dirty")
    conflicted.at(63, state="unknown")
    conflicted.at(65, state="dirty")
    assert _ages(conflicted) == [61]
    assert _written(conflicted, "flow.unstalled") == []


def test_needs_you_says_it_plainly_and_the_lesson_can_be_taken(conflicted: shared.Loop) -> None:
    """The row has no rule name in it, and the loop's own ready-check and pick accept the lesson."""
    conflicted.at(0)
    conflicted.at(61)
    stalls = needs.read_open_stalls(shared.START + timedelta(minutes=70))
    rows = needs.stall_rows(stalls, project="dev-org")
    assert rows == [("dev-org", "PR #7", "stalled: left in conflict with main", 70)]
    (issue,) = [filed for filed in conflicted.adapter.filed if RULE in filed.title]
    files = parse_slice(issue.body).expected_files
    assert files
    assert [path for path in files if not (shared.ROOT / path).is_file()] == []
    assert slice_reasons(issue, [issue]) == []
    assert pick([issue]) == issue
