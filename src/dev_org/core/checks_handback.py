"""Hand a red local check back to the engine while time is left (t-GH-1330).

A retry once stopped after 2.5 of its 22 minutes with a one-line type error,
and the draft was released without the engine ever seeing the failure. When
more than a quarter of the engine's budget is left, the engine now gets the
failing gate's output and one more turn before the draft is released.
"""

from __future__ import annotations

from contextlib import suppress
from typing import TYPE_CHECKING

from dev_org.agents.protocol import EngineError

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

#: The share of the engine's budget that must be left for a hand-back turn.
HANDBACK_SHARE = 0.25


def failed_gates(verification: dict[str, object]) -> list[dict[str, object]]:
    """The local check results that did not pass."""
    raw = verification.get("results", [])
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict) and not item.get("passed")]


def worth_a_turn(*, budget_s: int, elapsed_s: float) -> bool:
    """Whether more than a quarter of the engine's budget is still left."""
    return budget_s > 0 and budget_s - elapsed_s > budget_s * HANDBACK_SHARE


def handback_mandate(failed: list[dict[str, object]]) -> str:
    """The engine's prompt: each failing gate's command and the end of its output."""
    parts = ["dev-org's local checks failed on this branch. Fix the cause and commit the fix."]
    for item in failed:
        tail = item.get("tail")
        lines = [str(line) for line in tail] if isinstance(tail, list) else []
        parts.append(f"Gate `{item.get('command', '?')}` failed:\n" + "\n".join(lines))
    return "\n\n".join(parts)


def hand_back_red_checks(
    verification: dict[str, object],
    *,
    budget: tuple[int, float],
    engine_turn: Callable[[str, int], object],
    republish: Sequence[Callable[[], object]],
    reverify: Callable[[], dict[str, object]],
) -> dict[str, object]:
    """Give the engine one turn on a red check, then the checks' new word.

    ``budget`` is the engine's budget and the seconds already spent, both
    in seconds. ``engine_turn`` runs the engine with a prompt and the seconds left;
    each ``republish`` step runs in order (trailers, push), then
    ``reverify`` runs the checks again. Green checks, or too little time,
    return ``verification`` unchanged.
    """
    budget_s, elapsed_s = budget
    failed = failed_gates(verification)
    if not failed or not worth_a_turn(budget_s=budget_s, elapsed_s=elapsed_s):
        return verification
    with suppress(EngineError):  # a failed turn is not a new stop: the checks decide
        engine_turn(handback_mandate(failed), int(budget_s - elapsed_s))
    for step in republish:
        step()
    return reverify()
