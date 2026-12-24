"""Lift a split hold once its issue is rewritten (issue #3688, epic #3611).

``hold_failing_split.py`` holds an issue whose split keeps failing with
``needs:human`` and records ``flow.relieved`` with rule ``split_held`` and a
digest of the body. The usual fix is a rewritten body, after which the hold
only waits for somebody to remove the label. Each pass, this watch compares
every such issue's body with the digest; once they differ it calls the
caller's ``lift`` and records ``flow.relieved`` with rule
``split_hold_lifted``. That record also starts the issue's count of failed
splits again, since every ``flow.relieved`` does.

A hold a person put on has no ``split_held`` record, and a hold recorded
without a digest cannot tell an edit, so both keep their label. Removing the
label is the caller's job (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.flow.hold_failing_split import HOLD_LABEL, body_digest
from dev_org.core.flow.hold_failing_split import RULE as HELD_RULE

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from datetime import datetime

    from dev_org.core.board import BoardIssue

#: The rule ``flow.relieved`` names when a held split is lifted.
RULE = "split_hold_lifted"

#: The trace kinds this watch reads.
LIFT_EVENTS = ("flow.relieved",)


def _number(item: str) -> str:
    return item.removeprefix("GH-").removeprefix("#")


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else record


def _digest(payload: Mapping[str, object]) -> str:
    evidence = payload.get("evidence")
    return str(evidence.get("body") or "") if isinstance(evidence, dict) else ""


def held_splits(records: Iterable[Mapping[str, object]]) -> dict[str, str]:
    """Issue number -> body digest, for each split hold not yet lifted."""
    held: dict[str, str] = {}
    for record in records:
        payload = _payload(record)
        item = _number(str(payload.get("item") or ""))
        if payload.get("rule") == HELD_RULE and item:
            held[item] = _digest(payload)
        elif payload.get("rule") == RULE:
            held.pop(item, None)
    return held


def lifted_record(item: str, before: str, after: str, edited_at: datetime) -> dict[str, object]:
    """The ``flow.relieved`` payload for one lifted hold."""
    return {
        "spell": {"blocker": item, "waiting": 0},
        "rule": RULE,
        "item": item,
        "frees": [item],
        "evidence": {"edited_at": edited_at.isoformat(), "body_before": before, "body_after": after},
    }


@dataclass
class LiftHeldSplit:
    """Once per watch pass: lift each split hold whose issue body changed since the hold."""

    read: Callable[[], list[dict[str, object]]]
    issues: Callable[[], Sequence[BoardIssue]]
    lift: Callable[[str], None]
    emit: Callable[[str, dict[str, object]], None]
    clock: Callable[[], datetime]

    def step(self) -> list[str]:
        """Lift what is due this pass, and return the issues lifted."""
        held = {item: digest for item, digest in held_splits(self.read()).items() if digest}
        if not held:
            return []
        lifted: list[str] = []
        for issue in self.issues():
            item = _number(issue.external_id)
            if item in held and HOLD_LABEL in issue.labels and self._lifted(issue, held[item]):
                lifted.append(item)
        return lifted

    def _lifted(self, issue: BoardIssue, before: str) -> bool:
        after = body_digest(issue.body)
        if after == before:
            return False
        try:
            self.lift(issue.external_id)
        except (RuntimeError, OSError, ValueError) as error:  # a failed lift must not stop the loop
            self.emit("backlog.groom_lift_failed", {"external_id": issue.external_id, "error": str(error)})
            return False
        self.emit("flow.relieved", lifted_record(_number(issue.external_id), before, after, self.clock()))
        return True


__all__ = ["LIFT_EVENTS", "RULE", "LiftHeldSplit", "held_splits", "lifted_record"]
