"""Replay the stall of issue #3541 through the board loop and its rework relief (issue #4002).

On 23 December PR #3345 (issue #3303) and PR #3358 (issue #3181) were sent back
for rework while their issues waited for a split, and both sat for eleven hours.
Here the loop looks once a minute over the trace's own send-backs: the flow watch
names the sent-back pull requests in a ``flow.idle`` within 15 minutes, releases
each rework without the split, and leaves a rework that is already running alone.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.observe.flow.flow.idle_relief import ReworkRelief
from dev_org.core.observe.flow.flow.relief import ACTION, OUTCOME
from dev_org.core.observe.watch.idle_watch.idle_relief import check_relieved
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from collections.abc import Callable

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
#: The criterion's limit, plus the one look a minute that notices it.
NAMED_WITHIN = timedelta(minutes=16)

_Events = list[tuple[datetime, str, dict[str, object]]]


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


def _sent_back() -> list[tuple[datetime, str, int]]:
    """When each of the two issues was sent back, with its pull request, as the trace recorded it."""
    found = []
    for line in _TRACE.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        payload = record["payload"]
        if record["event_type"] == "loop.retry_after_review" and payload["external_id"] in {"3303", "3181"}:
            found.append(
                (datetime.fromisoformat(record["occurred_at"]), payload["external_id"], int(payload["pr"]))
            )
    return found


@dataclass
class _Replay:
    """The board loop over the two sent-back issues, looking once a minute on a test clock."""

    running: list[int] = field(default_factory=list)
    delivered: list[BoardIssue] = field(default_factory=list)
    events: _Events = field(default_factory=list)

    def run(self, minutes: int = 30) -> None:
        sent = _sent_back()
        clock = _Clock(sent[0][0])
        issues = [_issue("3303"), _issue("3181")]
        loop = BoardLoop(fetch=lambda: issues, deliver=self._deliver, on_event=self._record(clock))
        retry = _Retry()
        loop.review_retry = retry  # type: ignore[assignment]
        loop.rework_relief = ReworkRelief(clock=clock)
        for minute in range(minutes):
            clock.now = sent[0][0] + timedelta(minutes=minute)
            for at, key, pr in sent:
                if at <= clock.now:
                    retry.withheld[key] = f"PR #{pr}'s review was already sent back; it awaits a push"
            vars(loop)["_running_issues"] = list(self.running)  # a lane already reworking
            loop.run_once()

    def _deliver(self, chosen: BoardIssue) -> object:
        self.delivered.append(chosen)
        return {"pr": 1, "draft": False}

    def _record(self, clock: _Clock) -> Callable[[str, dict[str, object]], None]:
        return lambda kind, payload: self.events.append((clock.now, kind, payload))

    def of(self, kind: str) -> _Events:
        return [event for event in self.events if event[1] == kind]


def _prs(payload: dict[str, object]) -> list[object]:
    """The pull requests a ``flow.idle`` names."""
    prs = payload.get("prs")
    return list(prs) if isinstance(prs, list) else []


def test_the_replayed_trace_names_the_sent_back_prs_in_flow_idle_within_15_minutes() -> None:
    """Each sent-back pull request is named in a ``flow.idle`` within 15 minutes of its send-back."""
    replay = _Replay()
    replay.run()

    for sent_at, _key, pr in _sent_back():
        named = [at for at, _, payload in replay.of("flow.idle") if pr in _prs(payload)]
        assert named, f"PR #{pr} never named"
        assert named[0] - sent_at <= NAMED_WITHIN


def test_the_watch_picks_the_rework_without_the_split_and_records_how_to_undo_it() -> None:
    """Both reworks go to a lane without ``needs:split``; each release says what, why and its undo."""
    replay = _Replay()
    replay.run()

    actions = [payload for _, _, payload in replay.of("flow.relieved") if payload.get("action") == ACTION]
    assert sorted((a["pr"], a["issue"]) for a in actions) == [(3345, "3303"), (3358, "3181")]
    for action in actions:
        check_relieved(action)
        assert action["outcome"] == OUTCOME
        assert action["evidence"] == {"skip_reason": "needs split", "split_kept": True}
        assert f"issue #{action['issue']}" in str(action["undo"])
    assert sorted(issue.external_id for issue in replay.delivered) == ["3181", "3303"]
    assert all(issue.continues_own_pr and "needs:split" not in issue.labels for issue in replay.delivered)


def test_a_sent_back_pr_whose_rework_is_already_running_is_left_alone() -> None:
    """With issue #3303's rework running in a lane, only PR #3358 is named and released."""
    replay = _Replay(running=[3303])
    replay.run()

    named = {pr for _, _, payload in replay.of("flow.idle") for pr in _prs(payload)}
    released = {payload.get("pr") for _, _, payload in replay.of("flow.relieved")}
    assert (named, released) == ({3358}, {3358})
    assert [issue.external_id for issue in replay.delivered] == ["3181"]
