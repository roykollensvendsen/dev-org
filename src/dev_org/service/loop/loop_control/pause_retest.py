"""What ``dev-org start`` finds when it tests a paused loop's cause again (DEL-R9, issue #6797).

A loop pauses on broken checks (DEL-R64) or on a provider's refusal
(DEL-R20). ``dev-org start`` tests each cause again: a cause that is gone
lifts its pause, and the loop runs; a cause still there changes nothing,
and start says why and what to do next, then exits 1.
"""

from __future__ import annotations

import sys
from typing import NamedTuple

from dev_org.service.loop.loop_control import checks_pause, refusal_pause

#: The step a paused loop still waiting for a provider's reset leaves the operator.
WAIT_FOR_RESET = "nothing: the loop resumes by itself at the reset shown by dev-org status"


class Retest(NamedTuple):
    """One pause tested again: whether it was lifted, the line start says, and why not."""

    resumed: bool
    says: str
    why: str = ""
    next_step: str = ""


def _checks(pause: checks_pause.ChecksPauseFile) -> Retest | None:
    """Run a broken-checks pause's check on main again; None when the loop holds no such pause."""
    paused = pause.read()
    if paused is None:
        return None
    failure = checks_pause.lift_after_main_checks(pause)
    if failure is None:
        return Retest(resumed=True, says="the check passes on main; the pause for broken checks is lifted")
    check = str(paused.get("check") or "the check")
    return Retest(
        resumed=False,
        says="the loop stays paused on broken checks; nothing was changed",
        why=failure,
        next_step=f"make {check} pass on main, then dev-org start",
    )


def _refusal(pause: refusal_pause.RefusalPauseFile) -> Retest | None:
    """Lift a provider-refusal pause unless its reset is still to come; None when there is none."""
    answer = refusal_pause.answer_start(pause)
    if answer is None:
        return None
    if answer.lifted:
        return Retest(resumed=True, says=answer.says)
    return Retest(
        resumed=False,
        says="the loop stays paused on the provider's refusal; nothing was changed",
        why=answer.says,
        next_step=WAIT_FOR_RESET,
    )


def retest() -> list[Retest]:
    """Test every pause's cause again, the checks first; a held checks pause leaves the refusal alone."""
    checks = _checks(checks_pause.ChecksPauseFile())
    if checks is not None and not checks.resumed:
        return [checks]
    refusal = _refusal(refusal_pause.RefusalPauseFile())
    return [found for found in (checks, refusal) if found is not None]


def held(found: list[Retest]) -> Retest | None:
    """The first pause whose cause is still there, or None when every one was lifted."""
    return next((one for one in found if not one.resumed), None)


def say_held(one: Retest) -> int:
    """Say why the loop stays paused, in the ``why:`` and ``next:`` shape, and return exit code 1.

    The first line is written on its own: a text holding ``next:`` is read for
    the commands it suggests (CLI-R44), and ``dev-org start:`` is none.
    """
    sys.stdout.write(f"dev-org start: {one.says}\n")
    sys.stdout.write(f"  why:  {one.why}\n  next: {one.next_step}\n")
    return 1


def say_resumed(found: list[Retest]) -> None:
    """Say which pauses were lifted, one line each."""
    for one in found:
        sys.stdout.write(f"dev-org start: {one.says}\n")


__all__ = ["Retest", "held", "retest", "say_held", "say_resumed"]
