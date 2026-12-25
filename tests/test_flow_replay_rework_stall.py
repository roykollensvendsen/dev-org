"""Replay the skipped-rework stall of issue #3541 from its trace excerpt (issue #4091, epic #3611).

On 23 December PR #3345 (issue #3303) and PR #3358 (issue #3181) were sent
back for rework while their issues waited for a split, and the pick skipped
both for eleven hours. ``tests/fixtures/flow/stall_3541.jsonl`` keeps only the
records the flow watch reads: the two send-backs and the pick's skips of the
two issues. The board loop replays them on a fake clock, one look a minute,
with the rework relief it runs in ``dev-org work``: the watch names each held
rework in a ``flow.idle`` within 15 minutes of its first skip, releases it
with a ``flow.relieved`` that carries its evidence, and an attempt that ends
without a ready pull request takes the release back.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.flow.idle_relief import RULE, ReworkRelief, check_undone
from dev_org.core.flow.relief import ACTION, SKIP_REASON
from dev_org.core.labels import NEEDS_SPLIT_LABEL
from dev_org.core.stall.idle_relief import check_relieved

FIXTURE = Path(__file__).parent / "fixtures" / "flow" / "stall_3541.jsonl"
#: Each held issue with the pull request that was sent back for it.
HELD = {"3303": 3345, "3181": 3358}
LIMIT = timedelta(minutes=15)
#: The only records the flow watch reads from this stall: send-backs and the pick's skips.
READ_KINDS = frozenset({"loop.retry_after_review", "loop.skipped"})
_PRIVATE = re.compile(r"/home/|/Users/|gh[pousr]_[A-Za-z0-9]{8,}|github_pat_|sk-[A-Za-z0-9]{8,}|Bearer ")
_BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/dev_org/core/released_split.py\n\n"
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


def _first(kind: str, key: str) -> datetime:
    """When the excerpt first recorded ``kind`` for the issue ``key``."""
    return min(_at(r) for r in _records() if r["event_type"] == kind and _payload(r)["external_id"] == key)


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

    drafts: frozenset[str] = frozenset()
    delivered: list[str] = field(default_factory=list)
    events: _Events = field(default_factory=list)

    def run(self, minutes: int = 30) -> _Replay:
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
        for minute in range(minutes):
            self.clock.now = start + timedelta(minutes=minute)
            for at, key, pr in sent:
                if at <= self.clock.now:
                    retry.withheld[key] = f"PR #{pr}'s review was already sent back; it awaits a push"
            loop.run_once()
        return self

    def _deliver(self, chosen: BoardIssue) -> object:
        self.delivered.append(chosen.external_id)
        return {"pr": HELD[chosen.external_id], "draft": chosen.external_id in self.drafts}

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


def test_flow_idle_names_each_held_rework_within_15_minutes_of_its_skip() -> None:
    """Acceptance 2: a ``flow.idle`` names the held issue and its pull request as what blocks it."""
    replay = _Replay().run()

    for key, pr in HELD.items():
        named = [(at, p) for at, p in replay.of("flow.idle") if pr in p.get("prs", [])]  # type: ignore[operator]
        assert named, f"PR #{pr} never named"
        at, spell = named[0]
        assert at - _first("loop.skipped", key) <= LIMIT
        assert spell["blocker"] in spell["waiting"]  # type: ignore[operator]
        assert key in spell["waiting"]  # type: ignore[operator]
        assert spell["skip_reason"] == SKIP_REASON


def test_flow_relieved_releases_each_rework_with_its_evidence() -> None:
    """Acceptance 3: each rework is released with its evidence, and goes to a lane without the split."""
    replay = _Replay().run()

    relieved = [p for _, p in replay.of("flow.relieved") if p.get("action") == ACTION]
    assert sorted((str(p["issue"]), int(str(p["pr"]))) for p in relieved) == sorted(HELD.items())
    for payload in relieved:
        check_relieved(payload)
        assert payload["rule"] == RULE
        assert payload["evidence"] == {"skip_reason": SKIP_REASON, "split_kept": True}
        assert f"issue #{payload['issue']}" in str(payload["undo"])
    for key in HELD:
        [at] = [at for at, p in replay.of("flow.relieved") if p.get("issue") == key]
        assert at - _first("loop.skipped", key) <= LIMIT
    assert sorted(replay.delivered) == sorted(HELD)


def test_a_release_whose_rework_ends_as_a_draft_is_undone_and_not_repeated() -> None:
    """Acceptance 3: the relief is undone when issue #3303's rework ends as a draft, and holds after."""
    replay = _Replay(drafts=frozenset({"3303"})).run()

    [(_, undone)] = replay.of("flow.relief_undone")
    check_undone(undone)
    assert (undone["issue"], undone["pr"], undone["rule"]) == ("3303", HELD["3303"], RULE)
    assert replay.delivered.count("3303") == 1
    assert replay.delivered.count("3181") == 1


def test_an_undone_release_holds_the_issue_behind_its_split_again() -> None:
    """Acceptance 3: after ``undo``, the next look sees issue #3303 with its split, as before the release."""
    start = _first("loop.retry_after_review", "3303")
    clock = _Clock(start)
    relief = ReworkRelief(clock=clock)
    retry = _Retry(withheld={"3303": "PR #3345's review was already sent back; it awaits a push"})
    relief([_issue("3303")], retry, _ignore)
    clock.now = start + LIMIT
    [released] = relief([_issue("3303")], retry, _ignore)
    assert released.continues_own_pr
    assert NEEDS_SPLIT_LABEL not in released.labels

    relief.undo("3303")
    clock.now = start + 2 * LIMIT
    [held] = relief([_issue("3303")], retry, _ignore)
    assert NEEDS_SPLIT_LABEL in held.labels
    assert not held.continues_own_pr


def _ignore(kind: str, payload: dict[str, object]) -> None:
    del kind, payload
