"""Choose the engine's session adapters for the commands that read a session (issue #3692).

The session and transcript commands read an engine session's history, and the
diagnosis commands find Claude Code's session folders. Choosing which engine
store to read is this seam's job, so the service never carries the adapters
(ADR-DEV-012). The steer command already takes its adapter from
``dev_org.steer`` (issue #3870).
"""

from __future__ import annotations

from dev_org.agents.session_history import (
    Entry,
    SessionHistory,
    claude_code_folder,
    claude_code_projects_path,
    transcript_entries,
    transcript_supported,
)
from dev_org.agents.session_store import opencode_session_store

#: The adapter names the historical ``dev_org.cli`` surface still re-exports and mirrors.
ADAPTERS = (
    "SessionHistory",
    "claude_code_folder",
    "claude_code_projects_path",
    "opencode_session_store",
    "transcript_entries",
    "transcript_supported",
)

__all__ = [
    "ADAPTERS",
    "Entry",
    "SessionHistory",
    "claude_code_folder",
    "claude_code_projects_path",
    "entries",
    "history",
    "opencode_session_store",
    "transcript_entries",
    "transcript_supported",
]


def history() -> SessionHistory:
    """The session history read from the engine's own store."""
    return SessionHistory(store=opencode_session_store())


def entries(session_id: str) -> list[Entry]:
    """The engine's account of one session, as entries, oldest first."""
    return transcript_entries(opencode_session_store(), session_id)
