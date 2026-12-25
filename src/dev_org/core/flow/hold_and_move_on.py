"""Hold an idle spell's top blocker from grooming for a while when its split keeps failing (issue #3955).

In issue #3534 the split proposal for issue #863 failed 72 times, and every
groom round began with it again, so four other issues were never groomed.
Epic #3611 asks for a relief that undoes itself. When the open idle spell's
top blocker is an issue whose split failed :data:`FAILURES_IN_A_ROW` times
in a row, this watch records ``flow.relieved`` with rule :data:`RULE`, the
failure count and the time the hold ends (:data:`HOLD_HOURS` later).

No label is written: the groomer reads the active holds from the trace
(:func:`active_holds`) and skips a held issue. A hold lifts by itself when its
time is up, or at once when the issue body no longer matches the digest the
hold recorded. Reading the trace and skipping are the caller's job (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.flow.hold_failing_split import HOLD_EVENTS, body_digest, failing_splits
from dev_org.core.flow.ready_top_blocker import open_spell

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: How many split proposals in a row must fail before the top blocker is held.
FAILURES_IN_A_ROW = 3

#: How long a hold keeps the issue from grooming, in hours.
HOLD_HOURS = 6

#: The rule ``flow.relieved`` names for this hold.
RULE = "hold-and-move-on"

#: The trace kinds this watch and the groomer's skip read.
EVENTS = tuple(sorted({*HOLD_EVENTS, "flow.idle", "flow.idle_ended"}))


def _number(item: str) -> str:
    return item.removeprefix("GH-").removeprefix("#")


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else record


@dataclass(frozen=True)
class Hold:
    """One issue held from grooming until ``until``, with the digest of the body it saw."""

    item: str
    until: datetime
    body: str = ""

    def holds(self, now: datetime, body: str | None) -> bool:
        """Whether the hold still stands at ``now`` for the issue's current ``body`` (None: unknown)."""
        if now >= self.until:
            return False
        return body is None or not self.body or body_digest(body) == self.body


def _hold(payload: Mapping[str, object]) -> Hold | None:
    try:
        until = datetime.fromisoformat(str(payload.get("until") or ""))
    except ValueError:
        return None
    evidence = payload.get("evidence")
    body = str(evidence.get("body") or "") if isinstance(evidence, dict) else ""
    return Hold(_number(str(payload.get("item") or "")), until, body)


def recorded_holds(records: Iterable[Mapping[str, object]]) -> dict[str, Hold]:
    """Issue number -> its newest hold of this rule, as the trace recorded it."""
    holds: dict[str, Hold] = {}
    for record in records:
        payload = _payload(record)
        hold = _hold(payload) if payload.get("rule") == RULE else None
        if hold is not None and hold.item:
            holds[hold.item] = hold
    return holds


def active_holds(
    records: Iterable[Mapping[str, object]], now: datetime, bodies: Mapping[str, str]
) -> set[str]:
    """The issue numbers held at ``now``; ``bodies`` gives each issue's current body when known."""
    holds = recorded_holds(records)
    return {item for item, hold in holds.items() if hold.holds(now, bodies.get(item))}


def _top_issue(records: Iterable[Mapping[str, object]]) -> str | None:
    """The open idle spell's top blocker, when it is an issue."""
    spell = open_spell(records)
    item = "" if spell is None or spell.top is None else str(spell.top.get("item") or "")
    return _number(item) if item.startswith("#") else None


def held_record(item: str, failures: int, until: datetime, body: str) -> dict[str, object]:
    """The ``flow.relieved`` payload for one top blocker held from grooming."""
    evidence: dict[str, object] = {"kind": "split", "failures": failures}
    if body:
        evidence["body"] = body_digest(body)
    return {
        "spell": {"blocker": f"#{item}"},
        "rule": RULE,
        "item": item,
        "frees": [],
        "failures": failures,
        "until": until.isoformat(),
        "evidence": evidence,
        "undo": "the hold ends by itself at `until`, or at once when the issue body changes",
    }


def _no_body(_item: str) -> str:
    return ""


@dataclass
class HoldAndMoveOn:
    """Once per watch pass: hold the top blocker whose split keeps failing, for a set time."""

    read: Callable[[], list[dict[str, object]]]
    emit: Callable[[str, dict[str, object]], None]
    clock: Callable[[], datetime]
    body_of: Callable[[str], str] = _no_body
    limit: int = FAILURES_IN_A_ROW
    hours: float = HOLD_HOURS

    def step(self) -> list[str]:
        """Hold the top blocker when it is due this pass, and return the issues held."""
        records = self.read()
        item = _top_issue(records)
        run = next((run for run in failing_splits(records, self.limit) if run.external_id == item), None)
        if item is None or run is None:
            return []
        now, body = self.clock(), self.body_of(item)
        if item in active_holds(records, now, {item: body} if body else {}):
            return []
        until = now + timedelta(hours=self.hours)
        self.emit("flow.relieved", held_record(item, run.failures, until, body))
        return [item]


__all__ = [
    "EVENTS",
    "FAILURES_IN_A_ROW",
    "HOLD_HOURS",
    "RULE",
    "Hold",
    "HoldAndMoveOn",
    "active_holds",
    "held_record",
    "recorded_holds",
]
