"""Each form of BOARD-R19: one issue, its column and its ``Now`` line (issue #2436).

The table pins what the board shows for every form, so the rule table that
derives the state and the line can change shape without changing a word.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dev_org.model.board.board_states import STATE_COLUMN, IssueFacts, now_of, state_of

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
EARLIER = NOW - timedelta(minutes=2)
OLD = NOW - timedelta(days=3)
HUMAN = frozenset({"needs:human"})
SPLIT = frozenset({"needs:split"})
STOPPED = frozenset({"stopped"})

FORMS: dict[str, tuple[IssueFacts, str, str]] = {
    "running": (
        IssueFacts("1", attempt_under_way=True, last_life=EARLIER, started_at=EARLIER, attempt=2),
        "Running",
        "● running since 11:58, attempt 2",
    ),
    "running after the stop": (
        IssueFacts("1", attempt_under_way=True, last_life=EARLIER, loop_stopped=True, attempt=3),
        "Running",
        "● running on after the stop, attempt 3",
    ),
    "quiet": (
        IssueFacts("1", attempt_under_way=True, last_life=OLD),
        "Running",
        "‖ quiet since 18 Dec 12:00, attempt 1",
    ),
    "checking": (
        IssueFacts("1", pr_open=True, pr_number="40", started_at=EARLIER),
        "Checking",
        "◷ checking since 11:58, PR #40",
    ),
    "needs you, an ask": (
        IssueFacts("1", labels=HUMAN, ask="Which of the two contracts should win here?"),
        "Needs you",
        "? needs you: Which of the two…",
    ),
    "needs you, no ask": (
        IssueFacts("1", labels=HUMAN),
        "Needs you",
        "? needs you: a question",
    ),
    "needs you, stopped by the operator": (
        IssueFacts("1", labels=HUMAN, attempt_stopped=True, failed_at=EARLIER),
        "Needs you",
        "? needs you: stopped by you at 11:58",
    ),
    "partial": (
        IssueFacts("1", labels=SPLIT, partial_pr="41"),
        "Needs you",
        "◐ partial: must be split, PR #41",
    ),
    "failed": (
        IssueFacts("1", ready=True, attempt_failed=True, failed_at=OLD, failure_cause="tests failed"),
        "Ready",
        "✗ failed at 18 Dec 12:00: tests failed",
    ),
    "ready, a priority": (
        IssueFacts("1", ready=True, priority=2),
        "Ready",
        "○ ready, priority 2",
    ),
    "ready, held with a priority": (
        IssueFacts("1", ready=True, priority=2, hold="shares files with #11"),
        "Ready",
        "○ ready, shares files with #11",
    ),
    "ready, held without a priority": (
        IssueFacts("1", ready=True, hold="loop paused"),
        "Ready",
        "○ ready, loop paused",
    ),
    "ready, nothing known": (
        IssueFacts("1", ready=True),
        "Ready",
        "○ ready, ready",
    ),
    "waiting for an issue": (
        IssueFacts("1", wait_reason="#12 to close"),
        "Waiting",
        "… waiting for #12 to close",
    ),
    "waiting on a gate": (
        IssueFacts("1", wait_reason="no acceptance criteria"),
        "Waiting",
        "… waiting: no acceptance criteria",
    ),
    "waiting for the loop": (
        IssueFacts("1", attempt_stopped=True, loop_paused_or_stopped=True),
        "Waiting",
        "… waiting for the loop to start again",
    ),
    "waiting its turn": (
        IssueFacts("1"),
        "Waiting",
        "… waiting: its turn",
    ),
    "done": (
        IssueFacts("1", closed=True, closed_by_merge=True, merged_pr="42", merged_at=EARLIER),
        "Done",
        "✓ done: PR #42 merged at 11:58",
    ),
}


@pytest.mark.parametrize("form", list(FORMS))
def test_each_form_lands_in_its_column_with_its_line(form: str) -> None:
    facts, column, line = FORMS[form]
    state = state_of(facts, now=NOW)
    assert state is not None
    assert STATE_COLUMN[state] == column
    assert now_of(facts, state, now=NOW) == line


@pytest.mark.parametrize(
    "facts",
    [
        IssueFacts("1", labels=STOPPED, ready=True),
        IssueFacts("1", labels=STOPPED, ready=True, attempt_failed=True),
        IssueFacts("1", labels=STOPPED, ready=True, pr_open=True),
    ],
    ids=["ready", "failed with attempts left", "an open pull request"],
)
def test_a_stopped_label_waits_before_ready_and_checking(facts: IssueFacts) -> None:
    assert state_of(facts, now=NOW) == "waiting"


def test_needs_you_comes_before_a_stopped_label() -> None:
    facts = IssueFacts("1", labels=HUMAN | STOPPED, ready=True)
    assert state_of(facts, now=NOW) == "needs you"


@pytest.mark.parametrize(("last_life", "state"), [(EARLIER, "running"), (OLD, "quiet")])
def test_a_running_attempt_comes_before_a_stopped_label(last_life: datetime, state: str) -> None:
    facts = IssueFacts("1", labels=STOPPED, ready=True, attempt_under_way=True, last_life=last_life)
    assert state_of(facts, now=NOW) == state


def test_the_next_pick_says_so() -> None:
    facts = IssueFacts("1", ready=True, priority=2)
    assert now_of(facts, "ready", now=NOW, next_pick=True) == "○ ready, priority 2, next to be picked"


@pytest.mark.parametrize(
    "facts",
    [IssueFacts("1", is_epic=True), IssueFacts("1", closed=True)],
    ids=["an epic", "closed without a merge"],
)
def test_an_issue_without_a_card_has_no_state(facts: IssueFacts) -> None:
    assert state_of(facts, now=NOW) is None
