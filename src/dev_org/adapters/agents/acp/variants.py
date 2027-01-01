"""The engines that speak ACP: OpenCode and Hermes, each bound to its command.

Each variant only names its engine, pins its version and passes its command
to ``AcpAdapter``; everything else is the adapter's (issue #1596).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.agents.acp.adapter import AcpAdapter

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

#: The pinned engine/adapter version pairs (section 4.1: registered together).
#: OpenCode 2.4.3 fixes the ACP hang that left deliveries idle ("Free usage
#: limit" was a symptom of the old 2.0.29 falling back to free; the hang was
#: the engine not answering its session).
OPENCODE_VERSION = "2.4.3"
HERMES_VERSION = "0.21.3"


class OpenCodeApcAdapter(AcpAdapter):
    """OpenCode over ACP (``opencode acp``), per ADR-DEV-005."""

    engine_name = "opencode"
    engine_version = OPENCODE_VERSION

    def __init__(
        self,
        *,
        command: str = "opencode",
        version: str | None = None,
        trace_path: Path | None = None,
        event_sink: Callable[[dict[str, object]], None] | None = None,
        model: str | None = None,
        engine_env: Mapping[str, str] | None = None,
        scratch_root: Path | None = None,
    ) -> None:
        """Bind the adapter to the OpenCode command and the pinned version."""
        super().__init__(
            command=command,
            version=version,
            acp_args=("acp",),
            trace_path=trace_path,
            event_sink=event_sink,
            model=model,
            engine_env=engine_env,
            scratch_root=scratch_root,
        )


class HermesApcAdapter(AcpAdapter):
    """Hermes over ACP (``hermes-acp``), a documented fourth engine (ADR-DEV-009)."""

    engine_name = "hermes"
    engine_version = HERMES_VERSION

    def __init__(
        self,
        *,
        command: str = "hermes-acp",
        version: str | None = None,
        trace_path: Path | None = None,
        event_sink: Callable[[dict[str, object]], None] | None = None,
        model: str | None = None,
        engine_env: Mapping[str, str] | None = None,
        scratch_root: Path | None = None,
    ) -> None:
        """Bind the adapter to the Hermes ACP command and the pinned version."""
        super().__init__(
            command=command,
            version=version,
            trace_path=trace_path,
            event_sink=event_sink,
            model=model,
            engine_env=engine_env,
            scratch_root=scratch_root,
        )


__all__ = ["HERMES_VERSION", "OPENCODE_VERSION", "HermesApcAdapter", "OpenCodeApcAdapter"]
