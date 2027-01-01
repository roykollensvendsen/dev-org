"""Hold a top blocker whose split keeps failing for a set time, so the groomer moves on (issue #3955).

In issue #3534 the split proposal for issue #863 failed 72 times, and every
groom round began with it again, so four other issues were never groomed.
Epic #3611 asks for a relief that undoes itself. The top blocker is the item
the open idle spell names; before a spell is named it is the head of the
groomer's own queue, when others wait behind it. Once its split has failed
:data:`FAILURES_IN_A_ROW` times in a row, this watch records ``flow.relieved``
with :data:`RULE`, the failure count and the time the hold ends.

That record is the whole hold: no label is written. :func:`holds` reads the
newest one per issue, and :meth:`Hold.stands` says whether it still counts. It
ends when its time is up, or at once when the issue body changes. Skipping a
held issue is the groomer's job (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.hold_failing_split import HOLD_EVENTS, body_digest, failing_splits
from dev_org.core.observe.flow.flow.ready_top_blocker import open_spell

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from dev_org.core.observe.flow.flow.hold_failing_split import FailingSplit
    from dev_org.model.board.board import BoardIssue

#: The setting: how many split proposals in a row must fail before the top blocker is held.
FAILURES_IN_A_ROW = 3

#: The setting: how long a hold keeps the issue from the groomer.
HOLD_TIME = timedelta(hours=6)

#: The rule ``flow.relieved`` names for this relief.
RULE = "hold-and-move-on"

#: The trace kinds this watch reads.
EVENTS = (*HOLD_EVENTS, "flow.idle", "flow.idle_ended")

#: The trace kinds the holds are read from.
HOLD_RECORDS = ("flow.relieved",)

#: How the hold is taken back, quoted in its record.
UNDO = "the hold ends by itself at held_until, or at once when the issue body changes"


def issue_number(item: str) -> str:
    """The bare number of ``#N``, ``GH-N`` or ``N``."""
    return item.removeprefix("GH-").removeprefix("#")


@dataclass(frozen=True)
class Hold:
    """One recorded hold: when it ends, and the digest of the body it saw."""

    until: datetime
    body: str

    def stands(self, body: str, now: datetime) -> bool:
        """Whether the hold still counts at ``now`` for an issue whose body is ``body``."""
        return now < self.until and body_digest(body) == self.body


def _hold(payload: Mapping[str, object]) -> Hold | None:
    evidence = payload.get("evidence")
    if payload.get("rule") != RULE or not isinstance(evidence, dict):
        return None
    try:
        return Hold(datetime.fromisoformat(str(payload.get("held_until"))), str(evidence.get("body")))
    except ValueError:
        return None


def holds(records: Iterable[Mapping[str, object]]) -> dict[str, Hold]:
    """Issue number -> its newest hold by this rule, standing or not."""
    found: dict[str, Hold] = {}
    for record in records:
        payload = record.get("payload")
        hold = _hold(payload) if isinstance(payload, dict) else None
        if hold is not None and isinstance(payload, dict):
            found[issue_number(str(payload.get("item")))] = hold
    return found


def _top_blocker(records: Iterable[Mapping[str, object]], queue: Sequence[BoardIssue]) -> str | None:
    """The number of the issue the lanes are stuck on: the open spell's, else the queue's head."""
    spell = open_spell(records)
    if spell is not None and spell.top is not None:
        return issue_number(str(spell.top.get("item")))
    return issue_number(queue[0].external_id) if len(queue) > 1 else None


def held_record(
    run: FailingSplit, issue: BoardIssue, queue: Sequence[BoardIssue], until: datetime
) -> dict[str, object]:
    """The ``flow.relieved`` payload for one top blocker held from the groomer until ``until``."""
    others = [other.external_id for other in queue if other is not issue]
    return {
        "spell": {"blocker": run.external_id, "waiting": len(others)},
        "rule": RULE,
        "item": run.external_id,
        "frees": others,
        "failures": run.failures,
        "held_until": until.isoformat(),
        "evidence": {
            "kind": "split",
            "last_failure": {"error": run.error, "at": run.at},
            "body": body_digest(issue.body),
        },
        "undo": UNDO,
    }


@dataclass
class HoldAndMoveOn:
    """Once per watch round: hold the top blocker whose split keeps failing, for a set time."""

    read: Callable[[], list[dict[str, object]]]
    #: The issues the groomer would take, in its order.
    queue: Callable[[], Sequence[BoardIssue]]
    emit: Callable[[str, dict[str, object]], None]
    clock: Callable[[], datetime]
    limit: int = FAILURES_IN_A_ROW
    hold_time: timedelta = HOLD_TIME

    def step(self) -> list[str]:
        """Hold the top blocker when it is due, and return the issues held.

        A recorded hold starts the issue's count of failures again, so a hold
        that still stands is not recorded twice.
        """
        records = self.read()
        runs = {run.external_id: run for run in failing_splits(records, self.limit)}
        if not runs:
            return []
        queue = self.queue()
        top = _top_blocker(records, queue)
        issue = next((one for one in queue if issue_number(one.external_id) == top), None)
        if issue is None or top not in runs:
            return []
        until = self.clock() + self.hold_time
        self.emit("flow.relieved", held_record(runs[top], issue, queue, until))
        return [top]


__all__ = [
    "EVENTS",
    "FAILURES_IN_A_ROW",
    "HOLD_RECORDS",
    "HOLD_TIME",
    "RULE",
    "UNDO",
    "Hold",
    "HoldAndMoveOn",
    "held_record",
    "holds",
    "issue_number",
]
