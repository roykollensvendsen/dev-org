"""The Claude Code engine adapter and its two helpers (issue #4152).

``adapter`` holds the session, prompt and permissions; ``window`` sums the last
five hours' cost and refuses a delivery once the budget is spent; ``stream``
turns its transcript into events. This file re-exports the adapter's public
names, so ``dev_org.agents.claude_code`` keeps offering them (issue #4152).
"""

from __future__ import annotations

from dev_org.agents.claude_code.adapter import (
    CLAUDE_CODE_VERSION,
    CLAUDE_CODE_WINDOW,
    CREDENTIAL_FILES,
    ClaudeCodeAdapter,
)

__all__ = ["CLAUDE_CODE_VERSION", "CLAUDE_CODE_WINDOW", "CREDENTIAL_FILES", "ClaudeCodeAdapter"]
