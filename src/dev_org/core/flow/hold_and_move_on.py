"""Hold a top blocker whose split keeps failing for a while, so the groomer moves on (issue #3955).

In issue #3534 the split proposal for issue #863 failed 72 times, and every
groom round began with it again. When the issue the groomer is stuck on, the
idle spell's top blocker or the head of the groom queue, has failed its split
:data:`FAILURES_IN_A_ROW` times in a row, this watch records one
``flow.relieved`` with rule :data:`RULE`, the failure count and the time the
hold ends (:data:`HOLD_HOURS` later). No label is written: the hold is the
record, so it undoes itself. :func:`held_issues` reads the holds still
standing; a hold ends when its time is up, or at once when the issue body
no longer matches the digest the record kept (epic #3611).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.flow.hold_failing_split import HOLD_EVENTS, body_digest, failing_splits

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from dev_org.core.board import BoardIssue
    from dev_org.core.flow.hold_failing_split import FailingSplit

#: The rule ``flow.relieved`` names for this relief.
RULE = "hold-and-move-on"

#: The setting: failed split proposals in a row before the top blocker is held.
FAILURES_IN_A_ROW = 3

#: The setting: how many hours a hold lasts before it lifts by itself.
HOLD_HOURS = 6

#: The trace kinds this watch reads.
EVENTS = (*HOLD_EVENTS, "flow.idle", "flow.idle_ended")


def _key(item: object) -> str:
    return str(item or "").removeprefix("GH-").removeprefix("#")


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else record


def _moment(text: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text))
    except ValueError:
        return None


@dataclass(frozen=True)
class Hold:
    """One standing hold: until when, and the digest of the body it saw."""

    until: datetime
    body: str = ""


def _hold_of(payload: Mapping[str, object]) -> Hold | None:
    evidence = payload.get("evidence")
    if payload.get("rule") != RULE or not isinstance(evidence, dict):
        return None
    until = _moment(evidence.get("held_until"))
    return None if until is None else Hold(until, str(evidence.get("body") or ""))


def holds(records: Iterable[Mapping[str, object]]) -> dict[str, Hold]:
    """Issue number -> its newest hold, as the trace recorded them."""
    found: dict[str, Hold] = {}
    for record in records:
        payload = _payload(record)
        hold = _hold_of(payload)
        if hold is not None:
            found[_key(payload.get("item"))] = hold
    return found


def _stands(hold: Hold, body: str | None, now: datetime) -> bool:
    """Whether a hold still stands: its time is not up, and the body is the one it saw."""
    rewritten = body is not None and bool(hold.body) and body_digest(body) != hold.body
    return now < hold.until and not rewritten


def held_issues(
    records: Iterable[Mapping[str, object]], issues: Iterable[BoardIssue], now: datetime
) -> frozenset[str]:
    """The issue numbers whose hold still stands at ``now``, given the board's current bodies."""
    bodies = {_key(issue.external_id): issue.body for issue in issues}
    return frozenset(item for item, hold in holds(records).items() if _stands(hold, bodies.get(item), now))


def top_of_spell(records: Iterable[Mapping[str, object]]) -> str | None:
    """The issue number the open idle spell names as its top blocker, or None."""
    top: str | None = None
    for record in records:
        kind, payload = str(record.get("event_type") or ""), _payload(record)
        if kind == "flow.idle":
            named = payload.get("top_blocker")
            item = str(named.get("item") or "") if isinstance(named, dict) else ""
            top = _key(item) if item.startswith("#") else None
        elif kind == "flow.idle_ended":
            top = None
    return top


def hold_record(
    item: str, failures: int, until: datetime, waiting: Sequence[str], body: str = ""
) -> dict[str, object]:
    """The ``flow.relieved`` payload of one hold, with the failure count and when it ends."""
    evidence: dict[str, object] = {"kind": "split", "failures": failures, "held_until": until.isoformat()}
    if body:
        evidence["body"] = body_digest(body)
    return {
        "spell": {"blocker": item, "waiting": len(waiting)},
        "rule": RULE,
        "item": item,
        "frees": list(waiting),
        "failures": failures,
        "held_until": until.isoformat(),
        "evidence": evidence,
    }


@dataclass
class HoldAndMoveOn:
    """Once per watch pass: hold the top blocker whose split keeps failing, for a set time."""

    read: Callable[[], list[dict[str, object]]]
    issues: Callable[[], Sequence[BoardIssue]]
    #: The issue numbers waiting for the groomer, its queue's head first.
    waiting: Callable[[], Sequence[str]]
    emit: Callable[[str, dict[str, object]], None]
    clock: Callable[[], datetime]
    limit: int = FAILURES_IN_A_ROW
    hours: float = HOLD_HOURS

    def step(self) -> list[str]:
        """Hold the top blocker when it is due, and return the issues held."""
        records = self.read()
        queue = [_key(item) for item in self.waiting()]
        run = self._due(records, top_of_spell(records) or next(iter(queue), None))
        if run is None:
            return []
        board = list(self.issues())
        now = self.clock()
        if run.external_id in held_issues(records, board, now):
            return []
        body = next((issue.body for issue in board if _key(issue.external_id) == run.external_id), "")
        others = [item for item in queue if item != run.external_id]
        until = now + timedelta(hours=self.hours)
        self.emit("flow.relieved", hold_record(run.external_id, run.failures, until, others, body))
        return [run.external_id]

    def _due(self, records: Sequence[Mapping[str, object]], top: str | None) -> FailingSplit | None:
        """The run of failed splits of the top blocker, when it reached the limit."""
        return next((run for run in failing_splits(records, self.limit) if run.external_id == top), None)


__all__ = [
    "EVENTS",
    "FAILURES_IN_A_ROW",
    "HOLD_HOURS",
    "RULE",
    "Hold",
    "HoldAndMoveOn",
    "held_issues",
    "hold_record",
    "holds",
    "top_of_spell",
]
