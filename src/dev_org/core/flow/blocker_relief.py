"""Lift the named blocker of an idle spell by the one rule that fits it (issue #3878, epic #3611).

Once ``top_blocker.py`` names the item most waiting issues wait on, this
chooses the relief a rule decides and that can be undone, the three that
closed December's stalls by hand:

- ``prerequisites-closed``: an issue not labelled ``ready`` whose
  prerequisites are all closed gets the label (issue #3606);
- ``split-keeps-failing``: an issue whose split proposal failed
  :data:`FAILURES_IN_A_ROW` times in a row is held (issue #3534);
- ``rework-behind-split``: a sent-back rework skipped only because its issue
  waits for a split is released (issue #3541).

An owner's decision is never relieved: a ``needs:human`` label, a proposed
decision record, or a protected path. Each relief is one ``flow.relieved``
naming the rule, the blocker, the waiting issues, the evidence and the undo.
Doing the relief on the board is the caller's job (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.flow.hold_failing_split import FAILURES_IN_A_ROW
from dev_org.core.flow.relief import SKIP_REASON
from dev_org.core.labels import NEEDS_HUMAN_LABEL, READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: The three rules, in the order they are tried: a failing split is held before it is marked ready.
READY_RULE = "prerequisites-closed"
SPLIT_RULE = "split-keeps-failing"
REWORK_RULE = "rework-behind-split"
RULES = (SPLIT_RULE, REWORK_RULE, READY_RULE)

#: How a person takes each relief back, quoted in the record.
UNDO = {
    READY_RULE: f"remove the `{READY_LABEL}` label",
    SPLIT_RULE: f"remove the `{NEEDS_HUMAN_LABEL}` label the hold added",
    REWORK_RULE: "skip the rework again until the split is accepted",
}


@dataclass(frozen=True)
class Blocker:
    """What the board and the trace say about one named blocker."""

    item: str
    waiting: tuple[str, ...]
    labels: frozenset[str] = frozenset()
    open_prerequisites: tuple[str, ...] = ()
    split_failures: int = 0
    rework_skipped_for_split: bool = False
    proposed_decision: bool = False
    protected_paths: tuple[str, ...] = ()
    #: Plain facts quoted as the evidence.
    facts: Mapping[str, object] = field(default_factory=dict)


def owner_decision(blocker: Blocker) -> bool:
    """True when the blocker waits for the owner, so no rule may lift it."""
    return NEEDS_HUMAN_LABEL in blocker.labels or blocker.proposed_decision or bool(blocker.protected_paths)


def _fits(rule: str, blocker: Blocker) -> bool:
    if rule == READY_RULE:
        return READY_LABEL not in blocker.labels and not blocker.open_prerequisites
    if rule == SPLIT_RULE:
        return blocker.split_failures >= FAILURES_IN_A_ROW
    return blocker.rework_skipped_for_split


def choose_rule(blocker: Blocker) -> str | None:
    """The first rule that fits the blocker, or None for an owner's decision or no fit."""
    if owner_decision(blocker) or not blocker.waiting:
        return None
    return next((rule for rule in RULES if _fits(rule, blocker)), None)


def _evidence(rule: str, blocker: Blocker) -> dict[str, object]:
    found: dict[str, dict[str, object]] = {
        READY_RULE: {"open_prerequisites": [], "ready": False},
        SPLIT_RULE: {"failures": blocker.split_failures, "limit": FAILURES_IN_A_ROW},
        REWORK_RULE: {"skip_reason": SKIP_REASON, "split_kept": True},
    }
    return found[rule] | dict(blocker.facts)


def relieved_record(rule: str, blocker: Blocker) -> dict[str, object]:
    """The ``flow.relieved`` payload of one relief on the named blocker."""
    return {
        "spell": {"blocker": blocker.item, "waiting": len(blocker.waiting)},
        "rule": rule,
        "item": blocker.item,
        "blocker": blocker.item,
        "frees": list(blocker.waiting),
        "evidence": _evidence(rule, blocker),
        "undo": UNDO[rule],
    }


@dataclass
class BlockerRelief:
    """Lift a named blocker by its rule's action, and record it once."""

    actions: Mapping[str, Callable[[str], None]]
    emit: Callable[[str, dict[str, object]], None]

    def step(self, blocker: Blocker) -> dict[str, object] | None:
        """Relieve the blocker when a rule fits and its action succeeds; the record, or None."""
        rule = choose_rule(blocker)
        action = None if rule is None else self.actions.get(rule)
        if rule is None or action is None:
            return None
        try:
            action(blocker.item)
        except (RuntimeError, OSError, ValueError) as error:  # a failed relief must not stop the loop
            self.emit("flow.relief_failed", {"rule": rule, "item": blocker.item, "error": str(error)})
            return None
        record = relieved_record(rule, blocker)
        self.emit("flow.relieved", record)
        return record


__all__ = [
    "READY_RULE",
    "REWORK_RULE",
    "RULES",
    "SPLIT_RULE",
    "UNDO",
    "Blocker",
    "BlockerRelief",
    "choose_rule",
    "owner_decision",
    "relieved_record",
]
