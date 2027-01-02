"""Lint the changed files before the full local checks, and hand a failure back at once (issue #6329).

On 31.12 PR #6326 left a lint finding its engine never saw. The full local
checks took 414 s to name it, and by then no time was left for the engine to
fix it, so the draft was pushed red. Lint on the changed files takes seconds:
run first, its failure goes back to the engine while a turn still fits, and
the lint gates run again before the full checks start.

The room is counted as for a red check (:mod:`checks_handback`): the turn must
leave time for the lint gates and the full checks to run after it. The
attempt gives the rule its clock (:class:`Clock`) and the checks' own runner
(:class:`LintBox`).
"""

from __future__ import annotations

import subprocess
import time
from contextlib import suppress
from typing import TYPE_CHECKING, NamedTuple

from dev_org.core.delivery.checks.checks_handback import Room, decision, worth_a_turn
from dev_org.model.contracts.adapter_contracts.engine import DeliveryPartialError, EngineError

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Mapping, Sequence


class Clock(NamedTuple):
    """The delivery's clock before the full checks, in seconds and monotonic time."""

    delivery_s: int
    started: float
    checks_s: float

    def room(self, lint_s: float) -> Room:
        """The room now, keeping time for the lint gates and the full checks after a turn."""
        return Room(self.delivery_s, time.monotonic() - self.started, rerun_s=lint_s + self.checks_s)


class LintBox(NamedTuple):
    """Where and how the lint gates run: the checks' runner, folder, environment and timeout."""

    runner: Callable[..., subprocess.CompletedProcess[str]]
    folder: pathlib.Path
    env: Mapping[str, str]
    timeout_s: float

    def run(self, gate: str) -> tuple[int, str]:
        """One gate's exit code and whole output; a missing tool or a timeout says nothing, so passes."""
        try:
            done = self.runner(gate, cwd=self.folder, env=self.env, timeout=self.timeout_s)
        except FileNotFoundError, subprocess.TimeoutExpired:
            return 0, ""
        return done.returncode, f"{done.stdout or ''}\n{done.stderr or ''}"


#: The trace's event for the lint gates' word before the full checks.
LINT_FIRST_EVENT = "delivery.lint_first"

#: The hand-back prompt's first line.
LINT_FAILED = (
    "dev-org's lint gates failed on the files this branch changed, before the full local checks. "
    "Fix every finding below and commit the fix."
)


def no_lint(paths: Sequence[str]) -> tuple[str, ...]:
    """No lint gate for ``paths``: a repository that names its own checks lints in them."""
    del paths
    return ()


def failed_lint(gates: Sequence[str], run: Callable[[str], tuple[int, str]]) -> list[dict[str, object]]:
    """Each lint gate that failed, with its command and its whole output."""
    failed: list[dict[str, object]] = []
    for gate in gates:
        code, output = run(gate)
        if code != 0:
            failed.append({"command": gate, "output": output.strip()})
    return failed


def lint_mandate(failed: Sequence[dict[str, object]]) -> str:
    """The engine's prompt: each failing lint gate's command and its whole output."""
    parts = [LINT_FAILED]
    parts += [f"Gate `{item['command']}` failed:\n{item['output']}" for item in failed]
    return "\n\n".join(parts)


def lint_first(
    gates: Sequence[str],
    *,
    run: Callable[[str], tuple[int, str]],
    room: Callable[[float], Room],
    engine_turn: Callable[[str, int], object],
    republish: Sequence[Callable[[], object]] = (),
) -> dict[str, object] | None:
    """Run the lint gates; on a failure give the engine one turn when it fits, then lint again.

    ``room`` turns the lint gates' seconds into the delivery's clock, whose
    re-run holds those seconds and the full checks'. The result is the
    trace's word: None when no gate ran or every gate passed.
    """
    started = time.monotonic()
    failed = failed_lint(gates, run)
    if not failed:
        return None
    clock = room(time.monotonic() - started)
    given = worth_a_turn(room=clock)
    decided = decision(clock, given=given) | {"failed_gates": [item["command"] for item in failed]}
    if not given:
        return decided
    # A failed turn, or one ended at its seconds, is not a new stop: the checks decide.
    with suppress(EngineError, DeliveryPartialError):
        engine_turn(lint_mandate(failed), clock.turn_s)
    for step in republish:
        step()
    still = failed_lint(gates, run)
    return decided | {"after_turn": [item["command"] for item in still]}
