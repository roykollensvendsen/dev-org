"""Experts on other modules, started on demand and stopped when idle.

MOD-R6 and ADR-DEV-036 (issue #1032): a delivery agent working on one module
that needs something from another module asks that module's expert instead
of reading its code. The expert is started from the other module's agent
file, its part of the specification and its code; it answers, and it is
stopped once it has been idle for a while. Every question and answer goes to
the trace, and so does a read of another module's code, so a boundary that
leaks shows in the trace.

The core knows only the :class:`ExpertEngine` contract, never how an engine
starts a session (ADR-DEV-012). The caller injects the engine, the trace
writer and the clock.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from dev_org.core.plan.modules.module_scope import MODULE_ROOT, ModuleScope, module_folders

if TYPE_CHECKING:
    from collections.abc import Callable

IDLE_STOP_S = 600.0
"""How long an expert may sit without a question before it is stopped."""


class ExpertEngine(Protocol):
    """What the core needs from an engine to run a module's expert."""

    def start(self, module: str, brief: str) -> object:
        """Start an expert session from its brief and return its handle."""
        ...

    def answer(self, handle: object, question: str) -> str:
        """Ask the running expert one question and return its answer."""
        ...

    def stop(self, handle: object) -> None:
        """Stop the expert session."""
        ...


def expert_brief(module: str) -> str:
    """The brief an expert starts from: its agent file, specification and code."""
    scope = ModuleScope(name=module)
    return (
        f"You are the expert on the module `{module}`. Read its agent file "
        f"`{scope.agent_file}` first, then its specification and code in "
        f"`{scope.folder}`. Answer questions from agents on other modules "
        "about what this module offers through its contract. Change nothing; "
        "a question that needs a change in this module or its contract "
        "becomes an issue (MOD-R3)."
    )


def module_of(path: str) -> str | None:
    """The module whose folder holds a repository path, or None."""
    holders = [(folder, name) for name, folder in module_folders().items() if path.startswith(folder)]
    if holders:
        return max(holders)[1]
    prefix = f"{MODULE_ROOT}/"
    rest = path.removeprefix(prefix)
    if not path.startswith(prefix) or "/" not in rest:
        return None
    return rest.split("/", 1)[0]


@dataclass
class _Running:
    handle: object
    last_used: float


class ModuleExperts:
    """The experts running for the modules in work, one per module."""

    def __init__(
        self,
        engine: ExpertEngine,
        trace: Callable[[str, dict[str, object]], None],
        clock: Callable[[], float],
        *,
        idle_stop_s: float = IDLE_STOP_S,
    ) -> None:
        """Keep the injected engine, trace writer and clock."""
        self._engine = engine
        self._trace = trace
        self._clock = clock
        self._idle_stop_s = idle_stop_s
        self._running: dict[str, _Running] = {}

    def running(self) -> list[str]:
        """The modules whose expert is running, sorted."""
        return sorted(self._running)

    def ask(self, asker: str, module: str, question: str) -> str:
        """Ask the expert on ``module`` a question, starting it when needed."""
        now = self._clock()
        expert = self._running.get(module)
        if expert is None:
            handle = self._engine.start(module, expert_brief(module))
            expert = _Running(handle=handle, last_used=now)
            self._running[module] = expert
            self._trace("module_expert.started", {"module": module})
        self._trace("module_expert.question", {"asker": asker, "module": module, "question": question})
        answer = self._engine.answer(expert.handle, question)
        expert.last_used = self._clock()
        self._trace("module_expert.answer", {"asker": asker, "module": module, "answer": answer})
        return answer

    def stop_idle(self) -> list[str]:
        """Stop every expert idle past the bound; return their modules."""
        now = self._clock()
        idle = sorted(m for m, e in self._running.items() if now - e.last_used >= self._idle_stop_s)
        for module in idle:
            expert = self._running.pop(module)
            self._engine.stop(expert.handle)
            self._trace("module_expert.stopped", {"module": module, "reason": "idle"})
        return idle

    def stop_all(self) -> None:
        """Stop every running expert, as when the work ends."""
        for module in sorted(self._running):
            self._engine.stop(self._running.pop(module).handle)
            self._trace("module_expert.stopped", {"module": module, "reason": "done"})

    def record_read(self, reader: str, path: str) -> bool:
        """Trace a read of another module's code; return whether it crossed."""
        owner = module_of(path)
        if owner is None or owner == reader:
            return False
        self._trace("module_boundary.read", {"reader": reader, "module": owner, "path": path})
        return True
