"""Lift a split hold once its issue is rewritten or relabelled (issues #3688 and #3726, epic #3611).

``hold_failing_split.py`` holds an issue whose split keeps failing with
``stopped`` (``needs:human`` before issue #4496) and records ``flow.relieved`` with rule
``split-keeps-failing`` (``split_held`` in older traces) and digests of the
body and labels. The usual fix is a rewritten body or a changed label, after
which the hold only waits for somebody to remove ``stopped``. Each pass,
this watch compares every such issue's body and labels with the digests; once
either differs it calls the caller's ``lift`` and records ``flow.relieved``
with rule ``split_hold_lifted``. That record also starts the issue's count of
failed splits again, since every ``flow.relieved`` does.

Once the groomer takes the stopped issue back (``backlog.stopped_groomed``),
the hold is over: a later ``stopped`` is another stop, and never lifted here
(issue #4496).

A hold a person put on has no hold record, and a hold recorded without a
digest cannot tell an edit, so both keep their label. The hold label itself is
left out of the label digest. Removing the label is the caller's job
(ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.flow.hold_failing_split import HOLD_LABEL, OLD_RULE, body_digest, labels_digest
from dev_org.core.flow.hold_failing_split import RULE as HELD_RULE

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from datetime import datetime

    from dev_org.core.board import BoardIssue

#: The rule ``flow.relieved`` names when a held split is lifted.
RULE = "split_hold_lifted"

#: The trace kinds this watch reads.
_GROOMED = "backlog.stopped_groomed"
LIFT_EVENTS = ("flow.relieved", _GROOMED)

#: The rules a hold of a failing split was recorded under, the newest first.
_HELD_RULES = frozenset({HELD_RULE, OLD_RULE})


@dataclass(frozen=True)
class HeldDigests:
    """What a hold saw of its issue: digests of the body and the labels, empty when unknown."""

    body: str = ""
    labels: str = ""


def _number(item: str) -> str:
    return item.removeprefix("GH-").removeprefix("#")


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else record


def _digests(payload: Mapping[str, object]) -> HeldDigests:
    evidence = payload.get("evidence")
    if not isinstance(evidence, dict):
        return HeldDigests()
    return HeldDigests(str(evidence.get("body") or ""), str(evidence.get("labels") or ""))


def held_digests(records: Iterable[Mapping[str, object]]) -> dict[str, HeldDigests]:
    """Issue number -> what its hold saw, for each split hold not yet lifted."""
    held: dict[str, HeldDigests] = {}
    for record in records:
        payload = _payload(record)
        if record.get("event_type") == _GROOMED:
            held.pop(_number(str(payload.get("external_id") or "")), None)
            continue
        item = _number(str(payload.get("item") or ""))
        if payload.get("rule") in _HELD_RULES and item:
            held[item] = _digests(payload)
        elif payload.get("rule") == RULE:
            held.pop(item, None)
    return held


def held_splits(records: Iterable[Mapping[str, object]]) -> dict[str, str]:
    """Issue number -> body digest, for each split hold not yet lifted."""
    return {item: seen.body for item, seen in held_digests(records).items()}


def changes(issue: BoardIssue, seen: HeldDigests) -> dict[str, object]:
    """What changed on the issue since its hold: the body, the labels, or nothing (empty)."""
    changed: dict[str, object] = {}
    body = body_digest(issue.body)
    if seen.body and body != seen.body:
        changed.update(body_before=seen.body, body_after=body)
    labels = labels_digest(issue.labels)
    if seen.labels and labels != seen.labels:
        changed.update(labels_before=seen.labels, labels_after=labels)
    return changed


def lifted_record(item: str, before: str, after: str, edited_at: datetime) -> dict[str, object]:
    """The ``flow.relieved`` payload for one hold lifted on a rewritten body."""
    return lift_record(item, {"body_before": before, "body_after": after}, edited_at)


def lift_record(item: str, changed: Mapping[str, object], edited_at: datetime) -> dict[str, object]:
    """The ``flow.relieved`` payload for one lifted hold, with what changed as its evidence."""
    return {
        "spell": {"blocker": item, "waiting": 0},
        "rule": RULE,
        "item": item,
        "frees": [item],
        "evidence": {"edited_at": edited_at.isoformat(), **changed},
    }


@dataclass
class LiftHeldSplit:
    """Once per watch pass: lift each split hold whose issue body or labels changed since the hold."""

    read: Callable[[], list[dict[str, object]]]
    issues: Callable[[], Sequence[BoardIssue]]
    lift: Callable[[str], None]
    emit: Callable[[str, dict[str, object]], None]
    clock: Callable[[], datetime]

    def step(self) -> list[str]:
        """Lift what is due this pass, and return the issues lifted."""
        held = {item: seen for item, seen in held_digests(self.read()).items() if seen.body or seen.labels}
        if not held:
            return []
        lifted: list[str] = []
        for issue in self.issues():
            item = _number(issue.external_id)
            if item in held and HOLD_LABEL in issue.labels and self._lifted(issue, held[item]):
                lifted.append(item)
        return lifted

    def _lifted(self, issue: BoardIssue, seen: HeldDigests) -> bool:
        changed = changes(issue, seen)
        if not changed:
            return False
        try:
            self.lift(issue.external_id)
        except (RuntimeError, OSError, ValueError) as error:  # a failed lift must not stop the loop
            self.emit("backlog.groom_lift_failed", {"external_id": issue.external_id, "error": str(error)})
            return False
        self.emit("flow.relieved", lift_record(_number(issue.external_id), changed, self.clock()))
        return True


__all__ = [
    "LIFT_EVENTS",
    "RULE",
    "HeldDigests",
    "LiftHeldSplit",
    "changes",
    "held_digests",
    "held_splits",
    "lift_record",
    "lifted_record",
]
