"""End a split hold once its time runs out, so the groomer tries again (issue #3972, epic #3611).

``hold_failing_split.py`` holds an issue whose split proposal keeps failing
with ``needs:human`` and records ``flow.relieved`` with rule
``split-keeps-failing``. A hold is a relief, not a verdict: after
:data:`HOLD_HOURS` this watch removes the label through the caller's ``lift``
and records ``flow.relieved`` with rule ``split_hold_expired``, so the idle
lane proposes the split again. Every ``flow.relieved`` starts the issue's count
of failures again, so three more failures in a row hold it once more.

A person who removes the label ends the hold at once; this watch then finds
no label and leaves the issue alone. A hold lifted on an edit
(``lift_held_split.py``) is not expired again. Removing the label is the
caller's job (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.flow.hold_failing_split import HOLD_HOURS, HOLD_LABEL, OLD_RULE
from dev_org.core.flow.hold_failing_split import RULE as HELD_RULE
from dev_org.core.flow.lift_held_split import RULE as LIFTED_RULE

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from dev_org.core.board import BoardIssue

#: The rule ``flow.relieved`` names when a hold runs out.
RULE = "split_hold_expired"

#: The trace kinds this watch reads.
EXPIRE_EVENTS = ("flow.relieved",)

_HELD_RULES = frozenset({HELD_RULE, OLD_RULE})
_ENDED_RULES = frozenset({LIFTED_RULE, RULE})


def _number(item: str) -> str:
    return item.removeprefix("GH-").removeprefix("#")


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else record


def _moment(value: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo else None


def _hours(payload: Mapping[str, object]) -> float:
    """The hold's own length when it recorded one, else :data:`HOLD_HOURS`."""
    evidence = payload.get("evidence")
    hours = evidence.get("hold_hours") if isinstance(evidence, dict) else None
    return float(hours) if isinstance(hours, int | float) else float(HOLD_HOURS)


def held_until(records: Iterable[Mapping[str, object]]) -> dict[str, datetime]:
    """Issue number -> when its split hold runs out, for each hold not yet ended."""
    until: dict[str, datetime] = {}
    for record in records:
        payload = _payload(record)
        item, rule = _number(str(payload.get("item") or "")), payload.get("rule")
        at = _moment(record.get("occurred_at"))
        if rule in _HELD_RULES and item and at is not None:
            until[item] = at + timedelta(hours=_hours(payload))
        elif rule in _ENDED_RULES:
            until.pop(item, None)
    return until


def expired_record(item: str, until: datetime, now: datetime) -> dict[str, object]:
    """The ``flow.relieved`` payload for one hold that ran out."""
    return {
        "spell": {"blocker": item, "waiting": 0},
        "rule": RULE,
        "item": item,
        "frees": [item],
        "evidence": {"held_until": until.isoformat(), "expired_at": now.isoformat()},
    }


@dataclass
class ExpireHeldSplit:
    """Once per watch pass: end each split hold whose time ran out while its label stays."""

    read: Callable[[], list[dict[str, object]]]
    issues: Callable[[], Sequence[BoardIssue]]
    lift: Callable[[str], None]
    emit: Callable[[str, dict[str, object]], None]
    clock: Callable[[], datetime]

    def step(self) -> list[str]:
        """Expire what is due this pass, and return the issues freed."""
        now = self.clock()
        due = {item: until for item, until in held_until(self.read()).items() if until <= now}
        if not due:
            return []
        freed: list[str] = []
        for issue in self.issues():
            item = _number(issue.external_id)
            if item in due and HOLD_LABEL in issue.labels and self._expired(issue, due[item], now):
                freed.append(item)
        return freed

    def _expired(self, issue: BoardIssue, until: datetime, now: datetime) -> bool:
        try:
            self.lift(issue.external_id)
        except (RuntimeError, OSError, ValueError) as error:  # a failed lift must not stop the loop
            self.emit("backlog.groom_lift_failed", {"external_id": issue.external_id, "error": str(error)})
            return False
        self.emit("flow.relieved", expired_record(_number(issue.external_id), until, now))
        return True


__all__ = ["EXPIRE_EVENTS", "RULE", "ExpireHeldSplit", "expired_record", "held_until"]
