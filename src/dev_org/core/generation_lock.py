"""Generation 2 locks its specification against the loop (GEN-R46).

Generation 1 is an experiment: its rig may let the loop merge changes to its
own specification with the switch ``DEV_ORG_AUTONOMOUS_MERGE=specification``
(2026-12-12). From generation 2 the specification is locked: the parent
refuses to start a build, or to switch to a generation, whose settings grant
the protected class ``specification``, and the record's ``Kept apart`` line
names the switch's value (owner's decision, 18 December 2026).

This module owns that one decision. It reads the candidate's settings as a
plain mapping the caller hands in and knows no environment, file or adapter
(ADR-DEV-011, ADR-DEV-012).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The switch that grants protected classes autonomous merging.
SWITCH = "DEV_ORG_AUTONOMOUS_MERGE"

#: The protected class a locked generation never grants.
LOCKED_CLASS = "specification"

#: The first generation whose specification is locked.
FIRST_LOCKED_GENERATION = 2


def switch_value(settings: Mapping[str, str] | None) -> str:
    """The switch's raw value in the settings, stripped; empty when unset."""
    return str((settings or {}).get(SWITCH, "")).strip()


def granted_classes(settings: Mapping[str, str] | None) -> frozenset[str]:
    """The protected classes the settings grant autonomous merging.

    Parsed the way the merge gate reads the switch: comma-separated names,
    case-insensitive, blanks ignored.
    """
    raw = switch_value(settings)
    return frozenset(name.strip().lower() for name in raw.split(",") if name.strip())


def lock_refusal(generation: int, settings: Mapping[str, str] | None) -> str | None:
    """Why a build of ``generation`` with these settings may not start, or None.

    A generation from 2 on whose settings grant ``specification`` is refused,
    and the reason names the switch and its value so the owner sees what to
    change. Generation 1 keeps its experiment and is never refused here.
    """
    if generation < FIRST_LOCKED_GENERATION:
        return None
    if LOCKED_CLASS not in granted_classes(settings):
        return None
    return (
        f"generation {generation} locks its specification, but its settings grant it: "
        f"{SWITCH}={switch_value(settings)}; remove {LOCKED_CLASS} from {SWITCH}"
    )


def switch_text(value: str) -> str:
    """The ``Kept apart`` continuation that names the switch's value (GEN-R46)."""
    shown = value.strip()
    if not shown:
        return f"{SWITCH} unset: the specification waits for the owner"
    return f"{SWITCH}={shown}"


__all__ = [
    "FIRST_LOCKED_GENERATION",
    "LOCKED_CLASS",
    "SWITCH",
    "granted_classes",
    "lock_refusal",
    "switch_text",
    "switch_value",
]
