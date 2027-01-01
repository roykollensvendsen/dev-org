"""Replay the skipped-rework stall of issue #3541 from its trace excerpt (issue #4098, epic #3611).

On 23 December PR #3345 (issue #3303) and PR #3358 (issue #3181) were sent
back for rework while their issues waited for a split, and the pick skipped
both for eleven hours (issue #3541). ``tests/fixtures/flow/stall_3541.jsonl``
keeps only what the flow watch reads: the two send-backs and the pick's skips
of the two issues, with names and secrets removed. The board loop replays the
excerpt on a fake clock, one look a minute, with the rework relief ``dev-org
work`` runs. The replay records one ``flow.idle`` that groups both held
reworks under the split they wait on, at most 15 minutes after the lanes first
stood idle, and one ``flow.relieved`` per rework naming the rule that releases
it.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.observe.flow.flow.idle_relief import RULE, ReworkRelief
from dev_org.core.observe.flow.flow.relief import SKIP_REASON
from dev_org.core.observe.watch.idle_watch.idle_relief import check_relieved
from dev_org.model.board.board import BoardIssue
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL

FIXTURE = (Path(__file__).resolve().parents[7] / "tests") / "fixtures" / "flow" / "stall_3541.jsonl"
#: Each held issue with the pull request that was sent back for it.
HELD = {"3303": 3345, "3181": 3358}
LIMIT = timedelta(minutes=15)
#: The only records the flow watch reads from this stall: send-backs and the pick's skips.
READ_KINDS = frozenset({"loop.retry_after_review", "loop.skipped"})
#: A personal path or a token that must never be kept in a fixture.
_PRIVATE = re.compile(r"/home/|/Users/|gh[pousr]_[A-Za-z0-9]{8,}|github_pat_|sk-[A-Za-z0-9]{8,}|Bearer ")
_BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/dev_org/model/slices/released_split.py\n\n"
    "## Depends on\n\n- nothing\n"
)

_Events = list[tuple[datetime, str, dict[str, object]]]


def _records() -> list[dict[str, object]]:
    lines = FIXTURE.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _payload(record: dict[str, object]) -> dict[str, object]:
    payload = record["payload"]
    assert isinstance(payload, dict)
    return payload


def _at(record: dict[str, object]) -> datetime:
    return datetime.fromisoformat(str(record["occurred_at"]))


def _first_idle() -> datetime:
    """When the excerpt first shows the pick skipping a held rework: the lanes first stood idle."""
    return min(_at(r) for r in _records() if r["event_type"] == "loop.skipped")


def _sent_back() -> dict[str, datetime]:
    """When the excerpt sent back each held issue's pull request."""
    records = _records()
    return {
        str(_payload(r)["external_id"]): _at(r)
        for r in records
        if r["event_type"] == "loop.retry_after_review"
    }


def _first_skip(key: str) -> datetime:
    """When the excerpt first showed the pick skipping the issue ``key``."""
    matches = (
        r for r in _records() if r["event_type"] == "loop.skipped" and _payload(r)["external_id"] == key
    )
    return min(_at(r) for r in matches)


@dataclass
class _Retry:
    """The loop's sent-back step, filled from the excerpt's send-backs as trace time reaches them."""

    withheld: dict[str, str] = field(default_factory=dict)
    answered: dict[str, object] = field(default_factory=dict)

    def reopen(self, issues: list[BoardIssue], **_: object) -> list[BoardIssue]:
        return issues

    def as_answered(self, issues: list[BoardIssue]) -> list[BoardIssue]:
        return issues

    def spend(self, result: object, key: str, started: set[str]) -> None:
        """No release to use up here."""

    def drop_held(self, held: object) -> None:
        """No release to drop here."""


@dataclass
class _Clock:
    now: datetime

    def __call__(self) -> datetime:
        return self.now


def _issue(key: str) -> BoardIssue:
    return BoardIssue(
        key,
        f"issue {key}",
        labels=frozenset({"type:delivery", "prio:2", "ready", NEEDS_SPLIT_LABEL}),
        body=_BODY,
        has_open_pr=True,
        ready_by_operator=True,
    )


@dataclass
class _Replay:
    """The board loop over the excerpt's two issues, one look a minute from the first send-back."""

    delivered: list[str] = field(default_factory=list)
    events: _Events = field(default_factory=list)

    def run(self, minutes: int = 40, look: timedelta = timedelta(minutes=1)) -> _Replay:
        sent = [
            (_at(r), str(_payload(r)["external_id"]), str(_payload(r)["pr"]))
            for r in _records()
            if r["event_type"] == "loop.retry_after_review"
        ]
        start = min(at for at, _, _ in sent)
        self.clock = _Clock(start)
        issues = [_issue(key) for key in HELD]
        loop = BoardLoop(fetch=lambda: issues, deliver=self._deliver, on_event=self._record)
        retry = _Retry()
        loop.review_retry = retry  # type: ignore[assignment]
        self.relief = ReworkRelief(clock=self.clock)
        loop.rework_relief = self.relief
        for n in range(int(timedelta(minutes=minutes) / look)):
            self.clock.now = start + n * look
            for at, key, pr in sent:
                if at <= self.clock.now:
                    retry.withheld[key] = f"PR #{pr}'s review was already sent back; it awaits a push"
            loop.run_once()
        return self

    def _deliver(self, chosen: BoardIssue) -> object:
        self.delivered.append(chosen.external_id)
        return {"pr": HELD[chosen.external_id], "draft": False}

    def _record(self, kind: str, payload: dict[str, object]) -> None:
        self.events.append((self.clock.now, kind, payload))

    def of(self, kind: str) -> list[tuple[datetime, dict[str, object]]]:
        return [(at, payload) for at, seen, payload in self.events if seen == kind]


def test_the_excerpt_keeps_only_the_records_the_flow_watch_reads() -> None:
    """Acceptance 1: the two send-backs and the pick's skips of their issues, and nothing private."""
    records = _records()
    assert _PRIVATE.search(FIXTURE.read_text(encoding="utf-8")) is None
    assert all(set(r) == {"event_type", "occurred_at", "payload"} for r in records)
    assert {str(r["event_type"]) for r in records} == READ_KINDS
    assert {str(_payload(r)["external_id"]) for r in records} == set(HELD)
    sent = {
        str(_payload(r)["external_id"]): int(str(_payload(r)["pr"]))
        for r in records
        if r["event_type"] == "loop.retry_after_review"
    }
    assert sent == HELD
    assert records == sorted(records, key=_at)


def test_the_one_flow_idle_groups_both_reworks_under_the_split_within_15_minutes() -> None:
    """Acceptance 2: a single ``flow.idle`` names both held reworks within 15 minutes of first idle."""
    replay = _Replay().run()

    [(at, spell)] = replay.of("flow.idle")
    waiting = spell["waiting"]
    prs = spell["prs"]
    assert isinstance(waiting, list)
    assert isinstance(prs, list)
    assert sorted(waiting) == sorted(HELD)
    assert sorted(prs) == sorted(HELD.values())
    assert spell["skip_reason"] == SKIP_REASON
    assert at - _first_idle() <= LIMIT
    for key, pr in HELD.items():
        assert at - _first_skip(key) <= LIMIT
        assert key in spell["waiting"]  # type: ignore[operator]
        assert pr in spell["prs"]  # type: ignore[operator]


def test_with_looks_86_seconds_apart_the_reliefs_still_come_within_15_minutes() -> None:
    """At December's longest gap between looks, each act comes within 15 minutes of the look that saw it."""
    look = timedelta(seconds=86)
    replay = _Replay().run(look=look)
    sent = _sent_back()
    start = min(sent.values())

    def seen(key: str) -> datetime:
        """The first look at or after the issue's send-back."""
        return start + math.ceil((sent[key] - start) / look) * look

    [(named, _)] = replay.of("flow.idle")
    assert named - start <= LIMIT
    released = {str(p["issue"]): at for at, p in replay.of("flow.relieved") if p.get("issue") in HELD}
    assert sorted(released) == sorted(HELD)
    assert all(at - seen(key) <= LIMIT for key, at in released.items())


def test_the_release_records_the_rule_that_lets_each_rework_go() -> None:
    """Acceptance 3: one ``flow.relieved`` per rework, carrying the rule and its evidence."""
    replay = _Replay().run()

    relieved = {str(p["issue"]): p for at, p in replay.of("flow.relieved") if p.get("issue") in HELD}
    assert sorted(relieved) == sorted(HELD)
    for payload in relieved.values():
        check_relieved(payload)
        assert payload["rule"] == RULE
        assert payload["evidence"] == {"skip_reason": SKIP_REASON, "split_kept": True}
    assert sorted(replay.delivered) == sorted(HELD)
