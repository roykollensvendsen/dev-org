"""What one issue's engine sessions claimed, phase by phase (LOG-R34, DEL-R43).

Every ``session.usage`` record names its phase: ``work``, ``fix``, ``review``
or ``unstick``. This module adds up an issue's records, over every attempt,
for each phase on its own, so the owner can see where an expensive issue
spent its money. The figures are the engine's claims and keep the
``(claimed)`` mark. A phase no record reported reads ``unknown`` and is
``null`` in JSON; nothing is estimated and nothing reads as 0.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.entries.commands.status import show_claimed

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.foundation.state.models import Event

#: The phases LOG-R34 names, in the order a delivery meets them.
PHASES: tuple[str, ...] = ("work", "fix", "review", "unstick")

#: The phase of a usage record that names none, such as one written before phases were named.
UNNAMED = "unnamed"


@dataclass(frozen=True)
class PhaseCost:
    """One phase and what its sessions claimed, or None when no record reported it."""

    phase: str
    claimed: show_claimed.Claimed | None


def _phase_of(event: Event) -> str:
    """The phase one usage record names, or :data:`UNNAMED`."""
    payload = event.payload if isinstance(event.payload, dict) else {}
    phase = payload.get("phase")
    return phase if isinstance(phase, str) and phase else UNNAMED


def phase_costs(events: Iterable[Event]) -> tuple[PhaseCost, ...]:
    """Each phase of LOG-R34, then any other phase a record named, with its claimed sums.

    ``events`` are the issue's events over all its attempts; only its
    ``session.usage`` records count.
    """
    by_phase: dict[str, list[Event]] = {}
    for event in events:
        if event.event_type == "session.usage":
            by_phase.setdefault(_phase_of(event), []).append(event)
    others = sorted(name for name in by_phase if name not in PHASES)
    return tuple(
        PhaseCost(name, show_claimed.claimed_of(by_phase.get(name, ()))) for name in (*PHASES, *others)
    )


def phase_text(cost: PhaseCost) -> str:
    """One ``phase`` row: the phase, then its claimed tokens and money, or ``unknown``."""
    if cost.claimed is None:
        return f"{cost.phase}: unknown"
    return f"{cost.phase}: {show_claimed.tokens_and_money_text(cost.claimed)}"


def phase_fields(costs: Iterable[PhaseCost]) -> list[dict[str, object]]:
    """The rows as the ``cost_by_phase`` list of ``dev-org.issue.v1``, ``null`` where unknown."""
    return [
        {
            "phase": cost.phase,
            "tokens": None if cost.claimed is None else cost.claimed.tokens,
            "money": None if cost.claimed is None else show_claimed.money_field(cost.claimed),
        }
        for cost in costs
    ]


__all__ = ["PHASES", "UNNAMED", "PhaseCost", "phase_costs", "phase_fields", "phase_text"]
