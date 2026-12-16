"""The one place each engine dev-org can run declares itself (t-GH-1020).

Every engine sits behind the same adapter contract, but the service used to
know how they differ: a fixed list of names, and "is this claude-code?" for
the daily cap, the login, the trace and the model named in a commit. Each
engine now says those things once, here, as an :class:`EngineSpec`; the
service looks an engine up by name and asks its spec. Adding an engine is a
:func:`register` call and nothing in the service.

Loading engines from outside packages (plugins) is out of scope; this
registry is the step that makes that later move small.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from dev_org.agents.acp_adapter import OpenCodeApcAdapter
from dev_org.agents.claude_code import ClaudeCodeAdapter

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Mapping


@dataclass(frozen=True)
class EngineBuild:
    """What the service knows about one delivery, for an engine to build from.

    An engine takes what it needs and ignores the rest: OpenCode takes the
    model, its key and the trace; Claude Code takes the window budget and its
    spend ledger, because it runs on the operator's own login.
    """

    trace_path: pathlib.Path
    event_sink: Callable[[dict[str, object]], None] | None = None
    model: str | None = None
    engine_env: Mapping[str, str] = field(default_factory=dict)
    scratch_root: pathlib.Path | None = None
    budget_per_window: float | None = None
    spend_ledger: pathlib.Path | None = None


@dataclass(frozen=True)
class EngineSpec:
    """One engine's declaration: its name, how it is built, and how it differs.

    ``daily_cap`` marks an engine whose attempts per day the settings cap; the
    loop sends unfinished work to it and counts its attempts. ``owns_model``
    marks an engine that brings its own model and login, so the service's
    model and key gates are skipped and a commit names no model for it.
    ``local_only`` refuses a remote node. ``trace_name`` is the name the trace
    and a commit's ``Engine:`` line carry; empty means the adapter's own.
    """

    #: ``build`` returns an adapter of the delivery runner's contract; it is
    #: typed loosely because that contract lives in the core, above this layer.
    name: str
    build: Callable[[EngineBuild], Any]
    daily_cap: bool = False
    owns_model: bool = False
    local_only: bool = False
    trace_name: str = ""

    def named(self, adapter: object) -> str:
        """The name the trace and the commit carry for a built adapter."""
        return self.trace_name or str(getattr(adapter, "engine_name", "acp"))

    @property
    def label(self) -> str:
        """The issue label by which the operator sends an issue to this engine."""
        return f"engine:{self.name}"


_REGISTRY: dict[str, EngineSpec] = {}


def register(spec: EngineSpec) -> EngineSpec:
    """Declare an engine; a later declaration of the same name replaces it."""
    _REGISTRY[spec.name] = spec
    return spec


def unregister(name: str) -> None:
    """Take an engine out again (a test's made-up engine, after the test)."""
    _REGISTRY.pop(name, None)


def lookup(name: str) -> EngineSpec | None:
    """The engine declared under this name, or None when none is."""
    return _REGISTRY.get(name)


def names() -> tuple[str, ...]:
    """Every declared engine's name, in the order they were declared."""
    return tuple(_REGISTRY)


def capped_engine() -> EngineSpec | None:
    """The engine the loop sends unfinished work to: the first with a daily cap."""
    return next((spec for spec in _REGISTRY.values() if spec.daily_cap), None)


def _build_opencode(build: EngineBuild) -> OpenCodeApcAdapter:
    return OpenCodeApcAdapter(
        trace_path=build.trace_path,
        event_sink=build.event_sink,
        model=build.model,
        engine_env=dict(build.engine_env),
        scratch_root=build.scratch_root,
    )


def _build_claude_code(build: EngineBuild) -> ClaudeCodeAdapter:
    return ClaudeCodeAdapter(budget_per_window=build.budget_per_window, spend_ledger=build.spend_ledger)


register(EngineSpec(name="opencode", build=_build_opencode))
register(
    EngineSpec(
        name="claude-code",
        build=_build_claude_code,
        daily_cap=True,
        owns_model=True,
        local_only=True,
        trace_name="claude-code",
    )
)
