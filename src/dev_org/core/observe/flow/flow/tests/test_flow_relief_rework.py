"""The flow watch releases a rework that only a pending split held back (issue #3846).

On 23 December PR #3345 (issue #3303) and PR #3358 (issue #3181) were sent
back, but their issues waited for a split and nobody reworked them for eleven
hours (issue #3541). Past the limit, the flow watch records one
``release-rework`` action per pull request, and the next pick takes the rework.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.observe.flow.flow.idle_relief import IDLE_AFTER, ReworkRelief
from dev_org.core.observe.flow.flow.relief import ACTION, SKIP_REASON
from dev_org.core.observe.watch.idle_watch.idle_relief import check_relieved
from dev_org.model.board.board import BoardIssue

_TRACE = (
    (Path(__file__).resolve().parents[7] / "tests")
    / "data"
    / "idle_spells"
    / "3541_rework_behind_split.jsonl"
)
_BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/dev_org/model/slices/released_split.py\n\n"
    "## Depends on\n\n- nothing\n"
)
_STOP = "stop after the pick"
_ROUND = timedelta(minutes=15)

_Events = list[tuple[str, dict[str, object]]]


def _awaits(pr: str) -> str:
    return f"PR #{pr}'s review was already sent back; it awaits a push"


@dataclass
class _Retry:
    """The loop's sent-back step: each rework withheld until a push."""

    withheld: dict[str, str] = field(default_factory=dict)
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
    now: datetime

    def __call__(self) -> datetime:
        return self.now


def _issue(key: str) -> BoardIssue:
    return BoardIssue(
        key,
        "A split issue",
        labels=frozenset({"type:delivery", "prio:2", "ready", "needs:split"}),
        body=_BODY,
        has_open_pr=True,
        ready_by_operator=True,
    )


def _sent_back() -> dict[str, tuple[str, datetime]]:
    """Issue -> its sent-back pull request and when, as the trace of issue #3541 recorded it."""
    found: dict[str, tuple[str, datetime]] = {}
    for line in _TRACE.read_text().splitlines():
        record = json.loads(line)
        if record["event_type"] == "loop.retry_after_review":
            payload = record["payload"]
            found[payload["external_id"]] = (payload["pr"], datetime.fromisoformat(record["occurred_at"]))
    return {key: found[key] for key in ("3303", "3181")}


def _actions(events: _Events) -> list[dict[str, object]]:
    return [p for kind, p in events if kind == "flow.relieved" and p.get("action") == ACTION]


def _loop(issue: BoardIssue, clock: _Clock) -> tuple[BoardLoop, list[BoardIssue], _Events]:
    delivered: list[BoardIssue] = []
    events: _Events = []

    def deliver(chosen: BoardIssue) -> object:
        delivered.append(chosen)
        raise RuntimeError(_STOP)

    loop = BoardLoop(fetch=lambda: [issue], deliver=deliver, on_event=lambda e, p: events.append((e, p)))
    loop.review_retry = _Retry(withheld={issue.external_id: _awaits("3345")})  # type: ignore[assignment]
    loop.rework_relief = ReworkRelief(clock=clock)
    return loop, delivered, events


def test_a_rework_skipped_past_the_limit_for_a_split_gets_one_release_rework_action() -> None:
    """Past the limit, one ``release-rework`` names the PR and its issue, however many looks follow."""
    start = datetime.fromisoformat("2026-12-23T12:23:27+00:00")
    clock = _Clock(start)
    loop, _, events = _loop(_issue("3303"), clock)
    loop.run_once()
    assert _actions(events) == []
    for minutes in (20, 25, 30):
        clock.now = start + timedelta(minutes=minutes)
        loop.run_once()

    [action] = _actions(events)
    check_relieved(action)
    assert (action["pr"], action["issue"]) == (3345, "3303")
    assert action["evidence"] == {"skip_reason": SKIP_REASON, "split_kept": True}


def _release_after(gaps: list[timedelta]) -> timedelta | None:
    """How long after the first look the rework is released, with looks the given gaps apart."""
    start = datetime.fromisoformat("2026-12-23T12:23:27+00:00")
    clock = _Clock(start)
    loop, _, events = _loop(_issue("3303"), clock)
    loop.run_once()
    for gap in gaps:
        clock.now += gap
        loop.run_once()
        if _actions(events):
            return clock.now - start
    return None


def test_a_rework_skipped_just_short_of_the_limit_is_not_released_yet() -> None:
    """With looks a minute apart the split holds until minute 15, and the one release follows then."""
    assert _release_after([timedelta(minutes=1)] * 20) == IDLE_AFTER


def test_the_rework_is_released_at_the_last_look_inside_the_limit() -> None:
    """Looks 86 seconds apart: the release comes at 14:20, since the next look would come at 15:46."""
    assert _release_after([timedelta(seconds=86)] * 20) == timedelta(seconds=860)


def test_one_long_gap_never_releases_more_than_two_minutes_early() -> None:
    """One long first gap, then a look a minute: never released before 13 minutes have passed."""
    released = {
        minutes: _release_after([timedelta(minutes=minutes), *[timedelta(minutes=1)] * 5])
        for minutes in (12, 13, 14)
    }
    assert released == {12: IDLE_AFTER, 13: timedelta(minutes=13), 14: timedelta(minutes=14)}


def test_the_next_pick_takes_the_rework_before_the_split_and_keeps_the_split() -> None:
    """The released issue goes to the engine as a rework; the board issue keeps ``needs:split``."""
    start = datetime.fromisoformat("2026-12-23T12:23:27+00:00")
    clock = _Clock(start)
    issue = _issue("3303")
    loop, delivered, _ = _loop(issue, clock)
    loop.run_once()
    assert delivered == []
    clock.now = start + IDLE_AFTER
    loop.run_once()

    [chosen] = delivered
    assert chosen.external_id == "3303"
    assert chosen.continues_own_pr
    assert "needs:split" not in chosen.labels
    assert "needs:split" in issue.labels


def test_the_trace_of_3541_releases_both_prs_within_one_round() -> None:
    """Replayed from the trace, PR #3345 and PR #3358 are each released once within 15 minutes."""
    sent = _sent_back()
    first = min(at for _, at in sent.values())
    clock = _Clock(first)
    relief = ReworkRelief(clock=clock)
    retry = _Retry(withheld={key: _awaits(pr) for key, (pr, _) in sent.items()})
    issues = [_issue(key) for key in sent]
    events: _Events = []
    for minutes in range(16):
        clock.now = first + timedelta(minutes=minutes)
        relief(issues, retry, lambda e, p: events.append((e, p)))

    released = sorted((a["pr"], a["issue"]) for a in _actions(events))
    assert released == [(3345, "3303"), (3358, "3181")]
    assert len([kind for kind, _ in events if kind == "flow.relieved"]) == 2
    assert all(int(str(a["waited_minutes"])) <= _ROUND.total_seconds() // 60 for a in _actions(events))
