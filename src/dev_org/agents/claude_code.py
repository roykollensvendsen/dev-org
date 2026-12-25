"""The old address of the Claude Code adapter; it lives in ``dev_org.agents.claude_code`` (issue #4152)."""

from __future__ import annotations

from dev_org.agents.claude_code.adapter import (
    CLAUDE_CODE_VERSION,
    CLAUDE_CODE_WINDOW,
    CREDENTIAL_FILES,
    ClaudeCodeAdapter,
)

__all__ = ["CLAUDE_CODE_VERSION", "CLAUDE_CODE_WINDOW", "CREDENTIAL_FILES", "ClaudeCodeAdapter"]
