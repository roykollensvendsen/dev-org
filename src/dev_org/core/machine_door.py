"""The core's door to the machine facts the doctor checks (issue #3520, epic #3322).

The doctor asks the machine it runs on whether a program is installed and
what one short probe answers. The core defines that contract here as
``Machine``; the caller chooses the adapter that fulfils it (ADR-DEV-012),
so the core imports no adapter and a test can hand in a stub machine.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

#: The engine program the doctor's engine row looks for.
ENGINE_PROGRAM = "opencode"


@dataclass(frozen=True)
class Answer:
    """What one probe printed, and the code it ended with."""

    code: int
    out: str


class Machine(Protocol):
    """The machine facts the doctor needs: where a program is, and one probe's answer."""

    def find(self, program: str) -> str | None:
        """The path of ``program``, or None when it is not installed."""
        ...

    def ask(self, args: list[str]) -> Answer | None:
        """Run one short probe; None when it could not run at all."""
        ...


@dataclass(frozen=True)
class EngineFact:
    """Whether the engine is installed, and the version it names itself ("" when none)."""

    installed: bool
    version: str = ""


def engine(machine: Machine, program: str = ENGINE_PROGRAM) -> EngineFact:
    """The engine's fact: installed or not, and the first line its ``--version`` prints."""
    path = machine.find(program)
    if path is None:
        return EngineFact(installed=False)
    answer = machine.ask([path, "--version"])
    if answer is None or answer.code != 0 or not answer.out.strip():
        return EngineFact(installed=True)
    return EngineFact(installed=True, version=answer.out.strip().splitlines()[0])
