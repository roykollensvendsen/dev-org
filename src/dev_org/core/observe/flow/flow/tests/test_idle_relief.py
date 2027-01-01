"""A released rework that ends red again is taken back, and the split holds again (issue #3679).

The rework relief (issue #3620) lets a sent-back pull request be reworked while
its issue waits for a split. When that rework ends without a ready pull request,
the loop undoes the release and writes one ``flow.relief_undone``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.observe.flow.flow.idle_relief import RULE, UNDONE_FIELDS, ReworkRelief, check_undone
from dev_org.model.board.board import BoardIssue

_BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/dev_org/model/slices/released_split.py\n\n"
    "## Depends on\n\n- nothing\n"
)
_AWAITS = "PR #3345's review was already sent back; it awaits a push"
_START = datetime(2026, 12, 23, 6, 30, tzinfo=UTC)
_RED = {"pr": 3345, "draft": True, "outcome": "local_checks_failed"}
_READY = {"pr": 3345, "draft": False, "outcome": "complete"}

_Events = list[tuple[str, dict[str, object]]]


@dataclass
class _Retry:
    """The loop's sent-back step: the rework withheld until a push."""

    withheld: dict[str, str] = field(default_factory=lambda: {"3303": _AWAITS})
    answered: dict[str, object] = field(default_factory=dict)

    def reopen(self, issues: list[BoardIssue], **_: object) -> list[BoardIssue]:
        return issues

    def as_answered(self, issues: list[BoardIssue]) -> list[BoardIssue]:
        return issues

    def spend(self, result: object, key: str, started: set[str]) -> None:
        """No release to use up here (issue #4067)."""

    def drop_held(self, held: object) -> None:
        """No release to drop here (issue #4067)."""


def _issue() -> BoardIssue:
    return BoardIssue(
        "3303",
        "A split issue",
        labels=frozenset({"type:delivery", "prio:2", "ready", "needs:split"}),
        body=_BODY,
        has_open_pr=True,
        ready_by_operator=True,
    )


def _loop(result: object) -> tuple[BoardLoop, ReworkRelief, list[BoardIssue], _Events]:
    """A loop whose relief releases at once, and whose every attempt ends in ``result``."""
    delivered: list[BoardIssue] = []
    events: _Events = []

    def deliver(chosen: BoardIssue) -> object:
        delivered.append(chosen)
        if isinstance(result, Exception):
            raise result
        return result

    issue = _issue()
    loop = BoardLoop(fetch=lambda: [issue], deliver=deliver, on_event=lambda e, p: events.append((e, p)))
    loop.review_retry = _Retry()  # type: ignore[assignment]
    relief = ReworkRelief(clock=lambda: _START, idle_after=timedelta(0))
    loop.rework_relief = relief
    return loop, relief, delivered, events


def _undone(events: _Events) -> list[dict[str, object]]:
    return [payload for event, payload in events if event == "flow.relief_undone"]


def test_a_released_rework_that_ends_red_is_taken_back() -> None:
    """A rework ending in a draft is undone: one record names the issue, rule and end, and the split holds."""
    loop, relief, delivered, events = _loop(_RED)
    loop.run_once()

    assert [chosen.external_id for chosen in delivered] == ["3303"]
    assert _undone(events) == [{"rule": RULE, "issue": "3303", "pr": 3345, "end": "local_checks_failed"}]
    assert "3303" in relief.undone
    assert "3303" not in relief.relieved


def test_a_released_rework_that_ends_red_on_a_lane_is_taken_back() -> None:
    """A lane's worker ending red undoes the release too, not only the single pass."""
    loop, relief, delivered, events = _loop(_RED)
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)

    assert [chosen.external_id for chosen in delivered] == ["3303"]
    assert _undone(events) == [{"rule": RULE, "issue": "3303", "pr": 3345, "end": "local_checks_failed"}]
    assert "3303" in relief.undone


def test_a_released_rework_whose_attempt_fails_is_taken_back() -> None:
    """A delivery that raises is an end without a ready pull request too."""
    loop, _, _, events = _loop(RuntimeError("engine died"))
    loop.run_once()

    assert _undone(events) == [{"rule": RULE, "issue": "3303", "pr": None, "end": "failed"}]


def test_a_released_rework_that_ends_ready_is_never_undone() -> None:
    """A ready pull request keeps the release, and no record is written."""
    loop, relief, _, events = _loop(_READY)
    loop.run_once()

    assert _undone(events) == []
    assert "3303" in relief.relieved
    assert relief.undone == set()


def test_an_undone_issue_is_not_released_again_in_the_same_spell() -> None:
    """After the take-back the next looks keep the split, and nothing is delivered or recorded again."""
    loop, _, delivered, events = _loop(_RED)
    loop.run_once()
    loop.run_once()
    loop.run_once()

    assert len(delivered) == 1
    assert len([event for event, _ in events if event == "flow.relieved"]) == 1
    assert len(_undone(events)) == 1


def test_a_new_spell_may_release_an_undone_issue_again() -> None:
    """Once the issue leaves the split's hold, the spell is over and the take-back is forgotten."""
    relief = ReworkRelief(clock=lambda: _START, idle_after=timedelta(0))
    relief.undo("3303")
    relief([], _Retry(), lambda *_: None)
    assert relief.undone == set()


def test_the_undone_record_carries_every_catalogued_field() -> None:
    """The record's fields are fixed, and a payload missing one is refused."""
    loop, _, _, events = _loop(_RED)
    loop.run_once()
    (payload,) = _undone(events)
    check_undone(payload)
    assert tuple(payload) == UNDONE_FIELDS
    with pytest.raises(ValueError, match="end"):
        check_undone({"rule": RULE, "issue": "3303", "pr": 3345})
