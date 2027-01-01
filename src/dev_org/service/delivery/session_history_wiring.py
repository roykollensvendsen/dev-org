"""Hand the commands the engine session history reader (issue #4035, epic #3322).

The session, diagnose, transcript and flow lesson commands read an engine's
own session store and the Claude Code project folders. This composition root
in the service layer, beside ``look_wiring``, chooses the reader behind those
names, so neither the commands nor the service import the session adapters
(ADR-DEV-012).
"""

from __future__ import annotations

from dev_org.adapters.agents.session_history import (
    Entry,
    SessionHistory,
    claude_code_folder,
    claude_code_projects_path,
    transcript_entries,
    transcript_supported,
)
from dev_org.adapters.agents.session_store import opencode_session_store

__all__ = [
    "Entry",
    "SessionHistory",
    "claude_code_folder",
    "claude_code_projects_path",
    "opencode_session_store",
    "transcript_entries",
    "transcript_supported",
]
