"""One iteration: a frozen version, its decisions, and its slices.

An iteration takes exactly three things in — one frozen specification
version, its open decisions as the freeze left them, and its slices — and
nothing else steers it (GEN-R1). Approving the pull request that sets the
version's number freezes it: every open decision the owner did not change is
recorded ``taken by default``, one the owner marked ``hold`` stays open, and
the loop refuses, before any engine runs, a slice that names a rule or an
example a held decision lists under "Depends on it" (GEN-R3). Slices are
ordinary issues on the board in the milestone ``Iteration <n>``, never
repeated in a file (GEN-R4).

This module is pure decision and record logic. It names no engine and no
adapter, so a test double and the live board read alike; choosing who runs a
refused slice is the caller's job (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection

    from dev_org.core.generation.switch.version import SpecVersion

#: The three fates a freeze can record for an open decision.
TAKEN_BY_DEFAULT = "taken by default"
CHANGED = "changed"
HELD = "held"


@dataclass(frozen=True)
class OpenDecision:
    """An open decision as the specification states it, before the freeze.

    ``depends_on`` holds the rules and examples the decision lists under
    "Depends on it"; a slice that names one of them is refused when the
    decision is held (GEN-R3).
    """

    ident: str
    default: str
    depends_on: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class FrozenDecision:
    """One open decision as the freeze recorded it: how the owner left it."""

    ident: str
    default: str
    depends_on: tuple[str, ...] = field(default_factory=tuple)
    fate: str = TAKEN_BY_DEFAULT

    @property
    def open(self) -> bool:
        """A held decision alone stays open through the freeze."""
        return self.fate == HELD


def freeze_decisions(
    open_decisions: Collection[OpenDecision],
    changed: Collection[str] = (),
    held: Collection[str] = (),
) -> tuple[FrozenDecision, ...]:
    """The open decisions as the freeze leaves them (GEN-R3).

    Every decision the owner did not change is recorded ``taken by default``.
    A decision the owner changed is recorded ``changed``, and one marked
    ``hold`` keeps its fate ``held`` and stays open. ``hold`` wins when an
    owner both changes a decision and marks it hold: only a held decision
    stays open.
    """
    held_set = frozenset(held)
    changed_set = frozenset(changed)
    frozen = []
    for decision in open_decisions:
        if decision.ident in held_set:
            fate = HELD
        elif decision.ident in changed_set:
            fate = CHANGED
        else:
            fate = TAKEN_BY_DEFAULT
        frozen.append(
            FrozenDecision(
                ident=decision.ident,
                default=decision.default,
                depends_on=decision.depends_on,
                fate=fate,
            )
        )
    return tuple(frozen)


@dataclass(frozen=True)
class Iteration:
    """One round of work: exactly the three things GEN-R1 names.

    Slices are issue numbers on the board; the iteration names their
    milestone ``Iteration <n>`` and never a plan file (GEN-R4).
    """

    number: int
    version: SpecVersion
    decisions: tuple[FrozenDecision, ...]
    slices: tuple[int, ...] = field(default_factory=tuple)

    @property
    def milestone(self) -> str:
        """The board milestone the slices live in: ``Iteration <n>``."""
        return f"Iteration {self.number}"


def blocked_by_held(iteration: Iteration, named: Collection[str]) -> tuple[tuple[str, str], ...]:
    """The held decisions that refuse a slice, before any engine runs.

    Given the rules and examples a slice names, this returns one
    ``(decision, id)`` pair of idents for each id that a held decision lists
    under "Depends on it" (GEN-R3). An empty result means the slice is free
    to run. The caller — the loop, which does own a board — refuses the
    slice when the result is not empty.
    """
    named_set = frozenset(named)
    blocked: list[tuple[str, str]] = []
    for decision in iteration.decisions:
        if not decision.open:
            continue
        for depends in decision.depends_on:
            if depends in named_set and (decision.ident, depends) not in blocked:
                blocked.append((decision.ident, depends))
    return tuple(blocked)


__all__ = [
    "CHANGED",
    "HELD",
    "TAKEN_BY_DEFAULT",
    "FrozenDecision",
    "Iteration",
    "OpenDecision",
    "blocked_by_held",
    "freeze_decisions",
]
