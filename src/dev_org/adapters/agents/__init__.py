"""Agent adapter module: the engine-independent contract for an agent engine.

The contract is fixed by the specification (section 4.1) and lives in
``protocol.py``. Issue #8 adds the first two implementations: the OpenCode
ACP adapter (primary) and the OpenCode HTTP adapter (fallback), per
ADR-DEV-005. Issue #12 adds the Claude Code adapter behind the same
contract (section 10 step 2), its early step-5 delivery adds the Codex
adapter, and issue #32 adds Hermes over ACP as a documented fourth engine.
The core knows the protocol, never an engine's internal protocol.

Each adapter is imported on first use, not with the package: the ACP and
Claude libraries took 1.3 s to import, and every command that only needs
``protocol`` paid for them, ``dev-org top`` among them (issue #1391).
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dev_org.adapters.agents.acp import (
        HERMES_VERSION,
        OPENCODE_VERSION,
        AcpAdapter,
        HermesApcAdapter,
        OpenCodeApcAdapter,
    )
    from dev_org.adapters.agents.claude_code import CLAUDE_CODE_VERSION, ClaudeCodeAdapter
    from dev_org.adapters.agents.codex_adapter import CODEX_VERSION, CodexAdapter
    from dev_org.adapters.agents.http_adapter import OpenCodeHttpAdapter
    from dev_org.adapters.agents.sandbox.trajrl_adapter import TrajrlAdapter, TrajrlRun
    from dev_org.model.contracts.adapter_contracts.engine import AgentAdapter, Capabilities

#: Which module holds each name the package offers.
_HOME = {
    "HERMES_VERSION": "acp",
    "OPENCODE_VERSION": "acp",
    "AcpAdapter": "acp",
    "HermesApcAdapter": "acp",
    "OpenCodeApcAdapter": "acp",
    "CLAUDE_CODE_VERSION": "claude_code",
    "ClaudeCodeAdapter": "claude_code",
    "CODEX_VERSION": "codex_adapter",
    "CodexAdapter": "codex_adapter",
    "OpenCodeHttpAdapter": "http_adapter",
    "AgentAdapter": "protocol",
    "Capabilities": "protocol",
    "TrajrlAdapter": "sandbox.trajrl_adapter",
    "TrajrlRun": "sandbox.trajrl_adapter",
}


def __getattr__(name: str) -> object:
    """Import the module that holds ``name`` the first time it is asked for."""
    home = _HOME.get(name)
    if home is None:
        message = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(message)
    value = getattr(importlib.import_module(f"{__name__}.{home}"), name)
    globals()[name] = value
    return value


__all__ = [
    "CLAUDE_CODE_VERSION",
    "CODEX_VERSION",
    "HERMES_VERSION",
    "OPENCODE_VERSION",
    "AcpAdapter",
    "AgentAdapter",
    "Capabilities",
    "ClaudeCodeAdapter",
    "CodexAdapter",
    "HermesApcAdapter",
    "OpenCodeApcAdapter",
    "OpenCodeHttpAdapter",
    "TrajrlAdapter",
    "TrajrlRun",
]
