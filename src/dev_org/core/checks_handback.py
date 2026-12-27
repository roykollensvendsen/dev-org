"""Hand a red local check back to the engine while time is left (t-GH-1330).

A retry once stopped after 2.5 of its 22 minutes with a one-line type error,
and the draft was released without the engine ever seeing the failure. When
the delivery still has time for a short engine turn and one more run of the
local checks, the engine now gets the failing gate's output and one more turn
before the draft is released.

The room is measured against the delivery's own budget (t-GH-2491). It was
once measured against the engine's working budget, which already had the
checks' time taken off, while the time spent also counted the checks: the
checks were subtracted twice, and a delivery like PR #2488's never got its turn.

When the checks' JUnit file names the failing tests, the re-run is only those
tests (issue #3246): its time is their measured time, not a whole suite's, so
the turn fits. CI still runs everything before a merge.
"""

from __future__ import annotations

from contextlib import suppress
from typing import TYPE_CHECKING, NamedTuple

from dev_org.core.adapter_contracts.engine import DeliveryPartialError, EngineError
from dev_org.core.junit_results import JUNIT_FAILED
from dev_org.core.red_runs import waits_for_main

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

#: The shortest engine turn worth giving: less than this cannot fix and commit anything.
HANDBACK_MIN_TURN_S = 120
#: The seconds counted for a failing test with no measured time.
TEST_FLOOR_S = 5
#: The seconds counted for the gates other than the tests in a narrowed re-run.
OTHER_GATES_S = 60
#: The verification key marking a re-run that covered only the tests that had failed.
NARROWED = "narrowed_to"
#: The verification key marking a run in which no general check ran, so the head was not checked locally.
HEAD_NOT_CHECKED = "head_not_checked"


class Room(NamedTuple):
    """The delivery's clock at a red check, all in seconds.

    ``delivery_s`` is the delivery's whole budget, ``elapsed_s`` the time spent
    since the engine started, and ``rerun_s`` the time the checks need to run
    again after the turn (the time they just took). ``narrowed_to`` names the
    failing tests the re-run runs alone; empty for a full re-run. ``late_s``
    is the second, counted from the start, after which no general check
    starts (issue #3265); None when there is no such cutoff.
    """

    delivery_s: int
    elapsed_s: float
    rerun_s: float = 0.0
    narrowed_to: tuple[str, ...] = ()
    late_s: float | None = None

    @property
    def ends_s(self) -> float:
        """The second by which the turn and its re-run must be done: the late cutoff, or the budget."""
        return self.delivery_s if self.late_s is None else min(self.delivery_s, self.late_s)

    @property
    def turn_s(self) -> int:
        """The seconds an engine turn may take and still leave its re-run before the cutoff."""
        return int(self.ends_s - self.elapsed_s - self.rerun_s)


def failed_gates(verification: dict[str, object]) -> list[dict[str, object]]:
    """The local check results that did not pass."""
    raw = verification.get("results", [])
    if not isinstance(raw, list) or waits_for_main(verification):  # main's tests are not the change's (#4491)
        return []
    # A check a late delivery skipped did not fail; CI runs it (issue #3265).
    return [
        item for item in raw if isinstance(item, dict) and not item.get("passed") and not item.get("skipped")
    ]


def failing_tests(verification: Mapping[str, object]) -> tuple[str, ...]:
    """The failing tests the checks' JUnit file names, once each; empty when unknown."""
    raw = verification.get(JUNIT_FAILED)
    if not isinstance(raw, list):
        return ()
    names = [str(item.get("name")) for item in raw if isinstance(item, dict) and item.get("name")]
    return tuple(dict.fromkeys(names))


def rerun_s_for_tests(tests: Sequence[str], durations: Mapping[str, float]) -> float:
    """The seconds a re-run of ``tests`` alone takes: their time, a floor each, and the other gates."""
    return OTHER_GATES_S + sum(max(durations.get(test, 0.0), TEST_FLOOR_S) for test in tests)


def room_at_red(verification: Mapping[str, object], room: Room, durations: Mapping[str, float]) -> Room:
    """``room`` with its re-run narrowed to the failing tests when the JUnit file names them.

    Unknown failing tests, or a failure the tests did not cause, keep the full re-run.
    """
    tests = failing_tests(verification)
    if not tests:
        return room
    return room._replace(rerun_s=rerun_s_for_tests(tests, durations), narrowed_to=tests)


def worth_a_turn(*, room: Room) -> bool:
    """Whether the delivery's time left holds a useful turn plus a re-run of the checks."""
    return room.delivery_s > 0 and room.turn_s >= HANDBACK_MIN_TURN_S


def decision(room: Room, *, given: bool) -> dict[str, object]:
    """The trace's word on a hand-back: given or skipped, why, and the numbers behind it."""
    return {
        "given": given,
        "reason": "time left for a turn and a re-run" if given else "too little time left",
        "delivery_budget_s": room.delivery_s,
        "elapsed_s": round(room.elapsed_s),
        "rerun_s": round(room.rerun_s),
        "turn_s": room.turn_s,
        "late_s": None if room.late_s is None else round(room.late_s),
        "min_turn_s": HANDBACK_MIN_TURN_S,
        "rerun_tests": list(room.narrowed_to),
    }


def handback_mandate(failed: list[dict[str, object]]) -> str:
    """The engine's prompt: each failing gate's command and the end of its output."""
    parts = ["dev-org's local checks failed on this branch. Fix the cause and commit the fix."]
    for item in failed:
        tail = item.get("tail")
        lines = [str(line) for line in tail] if isinstance(tail, list) else []
        parts.append(f"Gate `{item.get('command', '?')}` failed:\n" + "\n".join(lines))
    return "\n\n".join(parts)


def red_check_decision(verification: dict[str, object], room: Room) -> dict[str, object] | None:
    """The trace's word on a red check's hand-back; None when the checks passed."""
    if not failed_gates(verification):
        return None
    return decision(room, given=worth_a_turn(room=room))


def hand_back_red_checks(
    verification: dict[str, object],
    *,
    budget: Room,
    engine_turn: Callable[[str, int], object],
    republish: Sequence[Callable[[], object]],
    reverify: Callable[[], dict[str, object]],
) -> dict[str, object]:
    """Give the engine one turn on a red check, then the checks' new word.

    ``budget`` is the delivery's clock (:class:`Room`). ``engine_turn`` runs
    the engine with a prompt and the seconds it may take; each ``republish``
    step runs in order (trailers, push), then ``reverify`` runs the checks
    again. Green checks, or too little time, return ``verification``
    unchanged; :func:`red_check_decision` gives the trace the reason.
    """
    failed = failed_gates(verification)
    if not failed or not worth_a_turn(room=budget):
        return verification
    # A failed turn, or one ended at its seconds (issue #5121), is not a new stop: the checks decide.
    with suppress(EngineError, DeliveryPartialError):
        engine_turn(handback_mandate(failed), budget.turn_s)
    for step in republish:
        step()
    return reverify()
