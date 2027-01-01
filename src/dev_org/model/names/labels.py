"""The labels that steer the loop, and only those (BOARD-R9).

The table is the whole vocabulary the selection knows. A label outside it
is ignored: it never makes an issue more or less likely to be picked
(BOARD-R11). ``area:<name>`` is the writer's own family and is never
created by dev-org.

Each name stands here once: the constants are the one place the label
words live, and the table below is built from them, so the strings can
never drift apart between the selector, the delivery runner, the comment
writer and the split carry-out. Modules that read or write a label
import its name from here and keep their historical module-level alias
where a caller already imports it from there.

This module is pure: it names the labels and decides which are missing.
The caller owns the adapter that creates them (the gateway), so the core
knows the contract, never how GitHub works (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable

#: A change to deliver. The loop may pick it once it is ready.
TYPE_DELIVERY_LABEL = "type:delivery"

#: An outcome that collects slices. Never delivered itself.
TYPE_EPIC_LABEL = "type:epic"

#: The operator's go: the loop may pick this slice.
READY_LABEL = "ready"

#: Waits for the operator, who must answer first.
NEEDS_HUMAN_LABEL = "needs:human"

#: Waits for the supervisor's code review, not the owner's (issue #4662).
#: Not yet in BOARD-R9's table below: the protected specification must add it first.
REVIEW_SUPERVISOR_LABEL = "review:supervisor"

#: dev-org gave up on it; its groomer looks at it again (DEL-R14, issue #4109).
STOPPED_LABEL = "stopped"

#: The owner took an issue from outside into the work (issue #4453).
#: Not yet in BOARD-R9's table below: the protected specification must add it first.
ACCEPTED_LABEL = "accepted"

#: Ran out of time. Must be split before more work runs.
NEEDS_SPLIT_LABEL = "needs:split"

#: Unfinished work kept as a draft. Never merged as it is.
PARTIAL_LABEL = "partial"


@dataclass(frozen=True)
class LabelSpec:
    """One label of the table: its name and the description GitHub shows."""

    name: str
    description: str


#: BOARD-R9's table, in its order.
LABELS = (
    LabelSpec(TYPE_DELIVERY_LABEL, "A change to deliver. The loop may pick it once it is ready."),
    LabelSpec(TYPE_EPIC_LABEL, "An outcome that collects slices. Never delivered itself."),
    LabelSpec("prio:1", "Priority 1: before all other work."),
    LabelSpec("prio:2", "Priority 2: the normal queue."),
    LabelSpec("prio:3", "Priority 3: when nothing above it is ready."),
    LabelSpec(READY_LABEL, "The operator's go: the loop may pick this slice."),
    LabelSpec(NEEDS_HUMAN_LABEL, "Waits for the operator. dev-org's newest note says what is asked."),
    LabelSpec(STOPPED_LABEL, "dev-org gave up. One try with the strongest engine, then set aside."),
    LabelSpec(NEEDS_SPLIT_LABEL, "Ran out of time. Must be split before more work runs."),
    LabelSpec(PARTIAL_LABEL, "Unfinished work kept as a draft. Never merged as it is."),
)

#: Every exact label name of the table.
KNOWN_LABELS = frozenset(spec.name for spec in LABELS)

#: The family the writer owns; known, but never created by dev-org.
AREA_PREFIX = "area:"

#: The family that names the one engine an issue is for (issue #4473).
#: Not yet in BOARD-R9's table above: the protected specification must add it first.
ENGINE_PREFIX = "engine:"

#: The two labels that say what an issue is.
TYPE_LABELS = frozenset({TYPE_DELIVERY_LABEL, TYPE_EPIC_LABEL})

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


def _found_words(found: Iterable[str]) -> str:
    """The labels a fault found, sorted, or ``none``."""
    return ", ".join(sorted(found)) or "none"


def type_label_fault(labels: Iterable[str]) -> str | None:
    """Why the issue's ``type:`` labels are wrong, naming them, or None with exactly one (BOARD-R10)."""
    found = type_labels(labels)
    if len(found) == 1:
        return None
    return f"not exactly one type label (found {_found_words(found)})"


def priority_label_fault(labels: Iterable[str]) -> str | None:
    """Why a delivery has no ``prio:`` label, or None when it has one or more (BOARD-R10)."""
    if any(label in PRIORITY_LABELS for label in labels):
        return None
    return "not exactly one priority (found none)"


def two_priorities_fault(labels: Iterable[str]) -> str | None:
    """Why a delivery has several ``prio:`` labels, naming them, or None with at most one (issue #6233)."""
    found = {label for label in labels if label in PRIORITY_LABELS}
    if len(found) <= 1:
        return None
    return f"more than one priority (found {_found_words(found)})"


def held_for_human(labels: Collection[str]) -> bool:
    """Whether the issue waits for a human: ``needs:human`` and not yet ``ready``.

    With no labels the body is read alone, so it counts as held and nothing is
    asked of it that only the operator could answer (issue #5307).
    """
    return not labels or (READY_LABEL not in labels and NEEDS_HUMAN_LABEL in labels)


def engine_names(labels: Iterable[str]) -> tuple[str, ...]:
    """The engines the issue's ``engine:`` labels name, sorted; at most one can be followed."""
    return tuple(sorted(label.removeprefix(ENGINE_PREFIX) for label in labels if _names_engine(label)))


def _names_engine(label: str) -> bool:
    return label.startswith(ENGINE_PREFIX)


def engine_label_fault(labels: Iterable[str], engines: Collection[str]) -> str | None:
    """Why the issue's engine label cannot be followed, or None when it can or there is none.

    ``engines`` names every engine that has lanes. An issue with a label that
    cannot be followed is never started on a guess (issue #4473).
    """
    named = engine_names(labels)
    if len(named) > 1:
        both = ", ".join(f"{ENGINE_PREFIX}{name}" for name in named)
        return f"it has more than one engine label ({both}); keep one"
    if named and named[0] not in engines:
        have = ", ".join(sorted(engines)) or "none"
        label = f"{ENGINE_PREFIX}{named[0]}"
        return f"its label {label} names an engine without lanes (engines with lanes: {have})"
    return None


def label_names(raw: object) -> list[str]:
    """The label names of a pull request as the board lists them, strings or objects."""
    if not isinstance(raw, list):
        return []
    names = (label.get("name") if isinstance(label, dict) else label for label in raw)
    return [str(name) for name in names if name]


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
    "ACCEPTED_LABEL",
    "AREA_PREFIX",
    "ENGINE_PREFIX",
    "KNOWN_LABELS",
    "LABELS",
    "NEEDS_HUMAN_LABEL",
    "NEEDS_SPLIT_LABEL",
    "PARTIAL_LABEL",
    "PRIORITY_LABELS",
    "READY_LABEL",
    "REVIEW_SUPERVISOR_LABEL",
    "STOPPED_LABEL",
    "TYPE_DELIVERY_LABEL",
    "TYPE_EPIC_LABEL",
    "TYPE_LABELS",
    "LabelSpec",
    "engine_label_fault",
    "engine_names",
    "ensure",
    "held_for_human",
    "is_known",
    "label_names",
    "missing",
    "priority_label",
    "priority_label_fault",
    "two_priorities_fault",
    "type_label_fault",
    "type_labels",
]
