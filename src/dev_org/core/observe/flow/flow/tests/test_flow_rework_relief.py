"""A sent-back PR that only a pending split holds is reworked after an idle spell (issue #3620).

On 23 December PR #3345 (issue #3303) was sent back while its issue waited for
a split, and the loop skipped the rework for eleven hours (issue #3541).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.observe.flow.flow.idle_relief import LIFTED, RULE, ReworkRelief
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring.flow_watch import rework_relief

_BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/dev_org/model/slices/released_split.py\n\n"
    "## Depends on\n\n- nothing\n"
)
_AWAITS = "PR #3345's review was already sent back; it awaits a push"
_STOP = "stop after the pick"
_START = datetime(2026, 12, 23, 6, 30, tzinfo=UTC)


@dataclass
class _Retry:
    """The loop's sent-back step as it stood on 23 December: the rework withheld, the issue skipped."""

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


@dataclass
class _Clock:
    now: datetime = _START

    def __call__(self) -> datetime:
        return self.now


def _issue(*labels: str) -> BoardIssue:
    return BoardIssue(
        "3303",
        "A split issue",
        labels=frozenset({"type:delivery", "prio:2", "ready", "needs:split", *labels}),
        body=_BODY,
        has_open_pr=True,
        ready_by_operator=True,
    )


_Events = list[tuple[str, dict[str, object]]]


def _loop(
    issue: BoardIssue, clock: _Clock, retry: _Retry | None = None
) -> tuple[BoardLoop, list[BoardIssue], _Events]:
    delivered: list[BoardIssue] = []
    events: _Events = []

    def deliver(chosen: BoardIssue) -> object:
        delivered.append(chosen)
        raise RuntimeError(_STOP)

    loop = BoardLoop(fetch=lambda: [issue], deliver=deliver, on_event=lambda e, p: events.append((e, p)))
    loop.review_retry = retry or _Retry()  # type: ignore[assignment]
    loop.rework_relief = ReworkRelief(clock=clock)
    return loop, delivered, events


def _relieved(events: list[tuple[str, dict[str, object]]]) -> list[dict[str, object]]:
    return [payload for event, payload in events if event == "flow.relieved"]


def test_the_next_free_lane_reworks_a_pr_only_a_split_held_through_an_idle_spell() -> None:
    """Before the spell the issue waits; after it the loop picks the rework, and the board keeps the split."""
    issue, clock = _issue(), _Clock()
    loop, delivered, _ = _loop(issue, clock)
    loop.run_once()
    assert delivered == []
    clock.now = _START + timedelta(minutes=20)
    loop.run_once()

    assert [chosen.external_id for chosen in delivered] == ["3303"]
    assert delivered[0].continues_own_pr
    assert "needs:split" not in delivered[0].labels
    assert "needs:split" in issue.labels  # the split waits until after the rework


def test_the_release_writes_one_record_naming_the_pr_issue_reason_and_wait() -> None:
    """One ``flow.relieved`` per release, however many looks follow it."""
    issue, clock = _issue(), _Clock()
    loop, _, events = _loop(issue, clock)
    loop.run_once()
    clock.now = _START + timedelta(minutes=20)
    loop.run_once()
    clock.now = _START + timedelta(minutes=25)
    loop.run_once()

    expected = {"rule": RULE, "pr": 3345, "issue": "3303", "lifted": LIFTED, "waited_minutes": 20}
    [record] = _relieved(events)
    assert {name: record[name] for name in expected} == expected


def test_a_pr_held_for_a_failing_check_or_a_human_is_left_alone() -> None:
    """A ``needs:human`` label or a withheld check keeps the issue waiting, and no record is written."""
    for issue, retry in (
        (_issue("needs:human"), _Retry()),
        (_issue(), _Retry(withheld={"3303": "PR #3345 is ready and waits for its failing check"})),
    ):
        clock = _Clock()
        loop, delivered, events = _loop(issue, clock, retry)
        loop.run_once()
        clock.now = _START + timedelta(minutes=30)
        loop.run_once()
        assert delivered == []
        assert _relieved(events) == []


def test_an_undone_release_lets_the_split_hold_again() -> None:
    """Undoing a release puts the split back in the pick's view, and it is not released again."""
    relief = ReworkRelief(clock=_Clock(_START), idle_after=timedelta(0))
    issue = _issue()
    assert "needs:split" not in relief([issue], _Retry(), lambda *_: None)[0].labels
    relief.undo("3303")
    assert "needs:split" in relief([issue], _Retry(), lambda *_: None)[0].labels


def test_the_wiring_hands_the_loop_a_relief_on_the_wall_clock() -> None:
    """The loop's wiring builds the relief the pick calls."""
    assert isinstance(rework_relief(), ReworkRelief)
