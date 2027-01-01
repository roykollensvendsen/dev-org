"""The board's ``Now`` never passes 38 characters, for any state (issue #6294).

BOARD-R19 gives every state of BOARD-R18 a form, and long pull request
numbers, questions, causes, holds and reasons must still fit: the words after
the state word are cut at a whole word with ``…``, while the mark and the
state word stay whole.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dev_org.model.board.board_states import (
    NOW_LIMIT,
    STATE_MARK,
    IssueFacts,
    build_cards,
    cut_at_word,
    state_of,
)

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
#: Another day, so the time takes its longest form (``18 Dec 12:00``).
OLD = NOW - timedelta(days=3)
FRESH = NOW - timedelta(minutes=2)
BIG = "123456789012"
LONG = "a very long reason that keeps on going well past the end of any board column"

#: One issue per state of BOARD-R18, each with the longest facts it can carry.
LONG_FACTS: dict[str, IssueFacts] = {
    "running": IssueFacts(BIG, attempt_under_way=True, last_life=FRESH, started_at=OLD, attempt=123456),
    "running after the stop": IssueFacts(
        BIG, attempt_under_way=True, last_life=FRESH, loop_stopped=True, attempt=123456789
    ),
    "quiet": IssueFacts(BIG, attempt_under_way=True, last_life=OLD, attempt=123456789),
    "checking": IssueFacts(BIG, pr_open=True, pr_number=BIG, started_at=OLD),
    "needs you": IssueFacts(BIG, labels=frozenset({"needs:human"}), ask=LONG),
    "partial": IssueFacts(BIG, labels=frozenset({"needs:split"}), partial_pr=BIG),
    "failed": IssueFacts(BIG, ready=True, attempt_failed=True, failed_at=OLD, failure_cause=LONG),
    "ready": IssueFacts(BIG, ready=True, priority=2, hold=LONG),
    "waiting": IssueFacts(BIG, wait_reason=LONG),
    "waiting for an issue": IssueFacts(BIG, wait_reason=f"#{BIG} to merge, and then the loop to start"),
    "done": IssueFacts(BIG, closed=True, closed_by_merge=True, merged_pr=BIG, merged_at=OLD),
}


def _now_line(facts: IssueFacts) -> tuple[str, str]:
    """The state and the ``Now`` the real card builder writes for one issue."""
    state = state_of(facts, now=NOW)
    assert state is not None
    (card,) = build_cards([facts], now=NOW)
    return state, card.now


def test_every_state_of_the_table_is_covered() -> None:
    states = {state_of(facts, now=NOW) for facts in LONG_FACTS.values()}
    assert states == set(STATE_MARK)


@pytest.mark.parametrize("case", list(LONG_FACTS))
def test_now_never_passes_the_limit(case: str) -> None:
    _state, line = _now_line(LONG_FACTS[case])
    assert len(line) <= NOW_LIMIT, line


@pytest.mark.parametrize("case", list(LONG_FACTS))
def test_now_starts_with_the_mark_and_the_state_word(case: str) -> None:
    state, line = _now_line(LONG_FACTS[case])
    assert line.startswith(f"{STATE_MARK[state]} {state}"), line


@pytest.mark.parametrize("case", ["needs you", "failed", "ready", "waiting"])
def test_a_long_line_is_cut_at_a_word(case: str) -> None:
    state, line = _now_line(LONG_FACTS[case])
    assert line.endswith("…"), line
    kept = line.removeprefix(f"{STATE_MARK[state]} {state}").removesuffix("…").split()
    assert kept[-1].strip(",:") in LONG.split(), line


def test_the_cut_keeps_whole_words() -> None:
    assert cut_at_word("one two three four", 12) == "one two…"


def test_the_cut_leaves_short_text_alone() -> None:
    assert cut_at_word("one two", 7) == "one two"


def test_the_cut_drops_a_trailing_comma() -> None:
    assert cut_at_word("one, two three", 8) == "one…"


def test_a_single_long_word_is_cut_inside_it() -> None:
    assert cut_at_word("abcdefghij", 5) == "abcd…"
