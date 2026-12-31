"""The lint gate runs on the changed files before the full local checks (issue #6329).

PR #6326 was pushed red on a lint finding the engine never saw: the full local
checks took seven minutes to name it, and by then no time was left to hand it
back. Lint takes seconds, so it now runs first, on the branch's changed files.
A failure goes back to the engine at once, with the gate's whole output, while
the time for a turn and the full checks after it is left; the lint gate then
runs again, and only then do the full checks start.
"""

from __future__ import annotations

import time
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.adapter_contracts.engine import DeliveryPartialError, EngineError
from dev_org.core.checks_handback import Room, decision, worth_a_turn

if TYPE_CHECKING:
    import pathlib
    import subprocess
    from collections.abc import Callable, Iterable, Sequence

#: The most output lines of one gate the engine is given, so a broken tree does not flood it.
MOST_LINES = 200
#: The files a lint gate reads: Python sources.
_LINTED = (".py", ".pyi")
#: The hand-back prompt's first paragraph.
_ASK = (
    "dev-org's lint gate failed on this branch's changed files, before the full local checks. "
    "Fix every finding below, run the same command again until it passes, and commit the fix."
)


@dataclass(frozen=True)
class Clock:
    """The delivery's clock as the lint gate sees it, in seconds since the engine started.

    ``reserve_s`` is the time the full local checks are expected to take after
    the turn; ``late_s`` is when no general check may start any more (None for never).
    """

    delivery_s: int
    elapsed_s: float
    reserve_s: float
    late_s: float | None = None

    def room(self, lint_s: float) -> Room:
        """The room for one turn that leaves a lint re-run and the full checks their time.

        The full checks must start before ``late_s`` and end within the budget,
        so the cutoff moves out by the checks' own time.
        """
        late = None if self.late_s is None else self.late_s + self.reserve_s
        return Room(self.delivery_s, self.elapsed_s, lint_s + self.reserve_s, late_s=late)


@dataclass(frozen=True)
class Gate:
    """The lint commands, and how one of them runs in the workspace."""

    commands: Sequence[str]
    run: Callable[[str], subprocess.CompletedProcess[str]]


def linted_files(changed: Iterable[str], workspace: pathlib.Path) -> tuple[str, ...]:
    """The changed files a lint gate reads that are still there; a deleted file is not linted."""
    return tuple(path for path in changed if path.endswith(_LINTED) and (workspace / path).is_file())


def on_files(command: str, files: Sequence[str]) -> str:
    """``command`` with each bare ``.`` path it lints replaced by ``files``.

    dev-org's gate lints the whole tree (``ruff check .``); narrowed to the
    changed files it takes seconds and names only the change's findings.
    """
    named = " ".join(files)
    return " ".join(named if word == "." else word for word in command.split(" "))


def run_gate(gate: Gate, files: Sequence[str]) -> list[dict[str, object]]:
    """Each lint command on ``files``: its command, whether it passed, its time and whole output."""
    results: list[dict[str, object]] = []
    for command in gate.commands:
        narrowed = on_files(command, files)
        started = time.monotonic()
        done = gate.run(narrowed)
        printed = f"{done.stdout or ''}\n{done.stderr or ''}".strip()
        results.append(
            {
                "command": narrowed,
                "passed": done.returncode == 0,
                "elapsed_s": time.monotonic() - started,
                "output": printed.splitlines()[:MOST_LINES],
            }
        )
    return results


def lint_mandate(failed: Sequence[dict[str, object]]) -> str:
    """The engine's prompt: each failing lint command and its whole output."""
    parts = [_ASK]
    for item in failed:
        output = item.get("output")
        lines = [str(line) for line in output] if isinstance(output, list) else []
        parts.append(f"Gate `{item.get('command', '?')}` failed:\n" + "\n".join(lines))
    return "\n\n".join(parts)


@dataclass(frozen=True)
class Turn:
    """What a hand-back turn needs: the engine's turn, and the steps that publish its fix."""

    engine_turn: Callable[[str, int], object]
    republish: Sequence[Callable[[], object]]


def lint_first(
    gate: Gate, files: Sequence[str], clock: Callable[[], Clock], turn: Turn
) -> dict[str, object] | None:
    """Lint the changed files, and give the engine one turn on a failure while there is room.

    ``clock`` is read once the gate has run. The answer is the trace's word on
    the hand-back, or None when there was nothing to lint or the gate passed.
    """
    if not gate.commands or not files:
        return None
    results = run_gate(gate, files)
    failed = [item for item in results if not item["passed"]]
    if not failed:
        return None
    lint_s = sum(float(str(item["elapsed_s"])) for item in results)
    room = clock().room(lint_s)
    given = worth_a_turn(room=room)
    decided = decision(room, given=given) | {"stage": "lint", "failed": [item["command"] for item in failed]}
    if not given:
        return decided
    return decided | _hand_back(gate, files, failed, (room, turn))


def _hand_back(
    gate: Gate, files: Sequence[str], failed: Sequence[dict[str, object]], at: tuple[Room, Turn]
) -> dict[str, object]:
    """Give the engine its turn on the failed lint, publish the fix, and lint again."""
    room, turn = at
    # A failed turn, or one ended at its seconds, is not a new stop: the gates decide.
    with suppress(EngineError, DeliveryPartialError):
        turn.engine_turn(lint_mandate(failed), room.turn_s)
    for step in turn.republish:
        step()
    again = run_gate(gate, files)
    return {"passed_after": all(item["passed"] for item in again)}
