"""The labels that steer the loop, and only those (BOARD-R9).

The table is the whole vocabulary the selection knows. A label outside it
is ignored: it never makes an issue more or less likely to be picked
(BOARD-R11). ``area:<name>`` is the writer's own family and is never
created by dev-org.

This module is pure: it names the labels and decides which are missing.
The caller owns the adapter that creates them (the gateway), so the core
knows the contract, never how GitHub works (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable


@dataclass(frozen=True)
class LabelSpec:
    """One label of the table: its name and the description GitHub shows."""

    name: str
    description: str


#: BOARD-R9's table, in its order.
LABELS = (
    LabelSpec("type:delivery", "A change to deliver. The loop may pick it once it is ready."),
    LabelSpec("type:epic", "An outcome that collects slices. Never delivered itself."),
    LabelSpec("prio:1", "Priority 1: before all other work."),
    LabelSpec("prio:2", "Priority 2: the normal queue."),
    LabelSpec("prio:3", "Priority 3: when nothing above it is ready."),
    LabelSpec("ready", "The operator's go: the loop may pick this slice."),
    LabelSpec("needs:human", "Waits for the operator. dev-org's newest note says what is asked."),
    LabelSpec("needs:split", "Ran out of time. Must be split before more work runs."),
    LabelSpec("partial", "Unfinished work kept as a draft. Never merged as it is."),
)

#: Every exact label name of the table.
KNOWN_LABELS = frozenset(spec.name for spec in LABELS)

#: The family the writer owns; known, but never created by dev-org.
AREA_PREFIX = "area:"

#: The two labels that say what an issue is.
TYPE_LABELS = frozenset({"type:delivery", "type:epic"})

#: The three labels that say how urgent a delivery is.
PRIORITY_LABELS = frozenset({"prio:1", "prio:2", "prio:3"})


def is_known(name: str) -> bool:
    """Whether a label belongs to the table (an ``area:`` label does)."""
    return name in KNOWN_LABELS or name.startswith(AREA_PREFIX)


def type_labels(labels: Iterable[str]) -> tuple[str, ...]:
    """The issue's ``type:`` labels, sorted; exactly one is required."""
    return tuple(sorted(label for label in labels if label in TYPE_LABELS))


def priority_label(labels: Iterable[str]) -> str | None:
    """The issue's one ``prio:`` label, or None when it has none or several."""
    found = sorted(label for label in labels if label in PRIORITY_LABELS)
    return found[0] if len(found) == 1 else None


def missing(existing: Iterable[str]) -> tuple[LabelSpec, ...]:
    """The table's labels that do not exist yet, in table order.

    An existing label is never returned: dev-org keeps its colour and
    description (BOARD-R9). No ``area:`` label is ever proposed.
    """
    present = set(existing)
    return tuple(spec for spec in LABELS if spec.name not in present)


def ensure(
    existing: Iterable[str],
    create: Callable[[str, str], object],
) -> tuple[str, ...]:
    """Create each missing label with its description; return their names.

    ``create`` is the caller's adapter method (the gateway's), so this
    stays pure policy. The loop calls it at start and ``dev-org init``
    once it is built (BOARD-R9, CLI-R32).
    """
    made: list[str] = []
    for spec in missing(existing):
        create(spec.name, spec.description)
        made.append(spec.name)
    return tuple(made)


__all__ = [
    "AREA_PREFIX",
    "KNOWN_LABELS",
    "LABELS",
    "PRIORITY_LABELS",
    "TYPE_LABELS",
    "LabelSpec",
    "ensure",
    "is_known",
    "missing",
    "priority_label",
    "type_labels",
]
