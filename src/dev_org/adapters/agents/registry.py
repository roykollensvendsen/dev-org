"""The one place each engine dev-org can run declares itself (t-GH-1020).

An engine registers its name, how its adapter is built, whether its attempts
per day are capped, and how it names itself in the trace and in commits. The
service looks an engine up here by name and never asks "is this claude-code?"
itself, so adding an engine is one :func:`register` call, not a core change
(ADR-DEV-012). Loading engines from outside packages (plugins) is out of scope.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from dev_org.adapters.agents.scripted_engine import ScriptedEngine

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Mapping

    # Each engine's library is loaded when its adapter is first built, never at import:
    # loading both took over a second before ``dev-org top`` drew anything.
    from dev_org.adapters.agents.acp import OpenCodeApcAdapter
    from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter
    from dev_org.adapters.agents.codex_adapter import CodexAdapter


@dataclass(frozen=True)
class EngineBuild:
    """What the service hands an engine's builder for one delivery."""

    trace_path: pathlib.Path
    model: str | None = None
    event_sink: Callable[[dict[str, object]], None] | None = None
    engine_env: Mapping[str, str] = field(default_factory=dict)
    scratch_root: pathlib.Path | None = None
    budget_per_window: float | None = None
    spend_ledger: pathlib.Path | None = None
    #: The default engine's adapter as the caller holds it, so a stand-in the
    #: caller swapped in reaches the default engine's builder; ``None`` builds
    #: the real adapter.
    default_adapter: Callable[..., Any] | None = None


@dataclass(frozen=True)
class EngineSpec:
    """One engine's declaration.

    ``own_login`` engines run on the operator's own login: they choose their
    own model (the commit names none), run on the local node only, and spend
    the subscription's window budget. ``daily_cap`` engines have a cap on
    their attempts per day. ``trace_name`` is the engine's name in the trace;
    ``None`` takes the built adapter's own ``engine_name``.
    """

    name: str
    build: Callable[[EngineBuild], Any]  # an adapter on the core's EngineAdapter contract
    daily_cap: bool = False
    own_login: bool = False
    trace_name: str | None = None

    def traced_as(self, adapter: object) -> str:
        """The name the trace and the session start record this engine under."""
        return self.trace_name or str(getattr(adapter, "engine_name", "acp"))


_REGISTRY: dict[str, EngineSpec] = {}


def register(spec: EngineSpec) -> EngineSpec:
    """Add (or replace) an engine's declaration; the caller keeps the spec."""
    _REGISTRY[spec.name] = spec
    return spec


def unregister(name: str) -> None:
    """Remove an engine's declaration, if there is one."""
    _REGISTRY.pop(name, None)


def lookup(name: str) -> EngineSpec | None:
    """The declaration of the engine named ``name``, or ``None``."""
    return _REGISTRY.get(name)


def names() -> tuple[str, ...]:
    """Every registered engine's name, in registration order."""
    return tuple(_REGISTRY)


def capped_engine() -> EngineSpec | None:
    """The engine the loop escalates to under a daily cap, if one is declared."""
    return next((spec for spec in _REGISTRY.values() if spec.daily_cap), None)


def opencode_adapter() -> type[OpenCodeApcAdapter]:
    """The OpenCode adapter class, its library loaded on this first call."""
    module = importlib.import_module("dev_org.adapters.agents.acp")
    loaded: type[OpenCodeApcAdapter] = module.OpenCodeApcAdapter
    return loaded


def _build_opencode(build: EngineBuild) -> OpenCodeApcAdapter:
    adapter = build.default_adapter or opencode_adapter()
    return adapter(
        trace_path=build.trace_path,
        event_sink=build.event_sink,
        model=build.model,
        engine_env=build.engine_env,
        scratch_root=build.scratch_root,
    )


def _build_claude_code(build: EngineBuild) -> ClaudeCodeAdapter:
    loaded: type[ClaudeCodeAdapter] = importlib.import_module(
        "dev_org.adapters.agents.claude_code"
    ).ClaudeCodeAdapter
    return loaded(
        budget_per_window=build.budget_per_window,
        spend_ledger=build.spend_ledger,
        trace_path=build.trace_path,
        model=build.model or None,  # the issue's model:<name>, or the default (issue #5271)
    )


def _build_codex(build: EngineBuild) -> CodexAdapter:
    del build  # Codex brings its own login and model, so it takes nothing from the build
    loaded: type[CodexAdapter] = importlib.import_module("dev_org.adapters.agents.codex_adapter").CodexAdapter
    return loaded()


def _build_scripted(build: EngineBuild) -> ScriptedEngine:
    return ScriptedEngine(event_sink=build.event_sink)


register(EngineSpec(name="opencode", build=_build_opencode))
register(EngineSpec(name="scripted", build=_build_scripted, trace_name="scripted"))
register(
    EngineSpec(
        name="claude-code",
        build=_build_claude_code,
        daily_cap=True,
        own_login=True,
        trace_name="claude-code",
    )
)
# Codex runs on the operator's ChatGPT login (A50). It is not ``daily_cap``: the
# loop escalates to Claude Code only; Codex's own cap is ``[codex] daily_attempts``.
register(EngineSpec(name="codex", build=_build_codex, own_login=True, trace_name="codex"))

__all__ = [
    "EngineBuild",
    "EngineSpec",
    "capped_engine",
    "lookup",
    "names",
    "opencode_adapter",
    "register",
    "unregister",
]
