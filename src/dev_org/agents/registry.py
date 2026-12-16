"""The one place each delivery engine declares itself (t-GH-1020).

Every engine dev-org can deliver on registers an :class:`EngineEntry`: its
name, how its adapter is built, whether its attempts are capped per day, and
how it names itself in the trace and in commits. The service looks an engine
up here by name and never asks which engine it is, so adding an engine means
adding an entry, never changing the service (ADR-DEV-012).

Loading engines from outside packages (plugins) is out of scope; the entries
below are the built-in ones.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from dev_org.agents.acp_adapter import OpenCodeApcAdapter
from dev_org.agents.claude_code import ClaudeCodeAdapter

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable


@dataclass(frozen=True)
class EngineBuild:
    """What the service hands an engine's builder for one delivery.

    ``model`` and ``engine_env`` are empty for an engine that brings its own
    login; ``window_budget`` and ``spend_ledger`` bind such an engine to the
    operator's subscription, and are unset for the others.
    """

    model: str | None = None
    trace_path: pathlib.Path | None = None
    event_sink: Any = None
    engine_env: dict[str, str] | None = None
    scratch_root: pathlib.Path | None = None
    window_budget: float | None = None
    spend_ledger: pathlib.Path | None = None


@dataclass(frozen=True)
class EngineEntry:
    """One engine as the service sees it.

    ``own_login`` marks an engine that brings its own model and credential:
    the service skips the model and key gates, runs it on the local node only,
    and names no model in its commits. ``daily_cap`` marks the engine whose
    attempts per day are capped, which the loop sends unfinished work to.
    ``trace_name`` is the name in the trace and the commit trailer; ``None``
    takes the built adapter's own ``engine_name``.
    """

    name: str
    title: str
    build: Callable[[EngineBuild], Any]
    daily_cap: bool = False
    own_login: bool = False
    trace_name: str | None = None

    def named(self, adapter: object) -> str:
        """The name this engine's attempt carries in the trace and in commits."""
        return self.trace_name or str(getattr(adapter, "engine_name", self.name))


_ENTRIES: dict[str, EngineEntry] = {}


def register(entry: EngineEntry) -> None:
    """Add an engine; a second entry under the same name replaces the first."""
    _ENTRIES[entry.name] = entry


def unregister(name: str) -> None:
    """Remove an engine by name; an unknown name is no error."""
    _ENTRIES.pop(name, None)


def lookup(name: str) -> EngineEntry | None:
    """The engine registered under ``name``, or ``None``."""
    return _ENTRIES.get(name)


def names() -> tuple[str, ...]:
    """Every registered engine's name, in the order they were registered."""
    return tuple(_ENTRIES)


def capped_engine() -> EngineEntry | None:
    """The engine whose attempts are capped per day, if one is registered."""
    return next((entry for entry in _ENTRIES.values() if entry.daily_cap), None)


def _build_opencode(build: EngineBuild) -> OpenCodeApcAdapter:
    return OpenCodeApcAdapter(
        trace_path=build.trace_path,
        event_sink=build.event_sink,
        model=build.model,
        engine_env=build.engine_env,
        scratch_root=build.scratch_root,
    )


def _build_claude_code(build: EngineBuild) -> ClaudeCodeAdapter:
    return ClaudeCodeAdapter(budget_per_window=build.window_budget, spend_ledger=build.spend_ledger)


register(EngineEntry(name="opencode", title="OpenCode", build=_build_opencode))
register(
    EngineEntry(
        name="claude-code",
        title="Claude Code",
        build=_build_claude_code,
        daily_cap=True,
        own_login=True,
        trace_name="claude-code",
    )
)

__all__ = ["EngineBuild", "EngineEntry", "capped_engine", "lookup", "names", "register", "unregister"]
