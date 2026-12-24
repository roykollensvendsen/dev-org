"""Choose the engine's session adapters for the commands that read or steer a session (issue #3692).

The session, steer and transcript commands read an engine session's history
and steer a running one. Choosing which engine store and steer to use is this
seam's job, so the service never carries the adapters (ADR-DEV-012).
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
from dev_org.agents.session_steer import SessionSteer, SteerError
from dev_org.agents.session_store import opencode_session_store

#: The adapter names the historical ``dev_org.cli`` surface still re-exports and mirrors.
ADAPTERS = (
    "SessionHistory",
    "SessionSteer",
    "SteerError",
    "claude_code_folder",
    "claude_code_projects_path",
    "opencode_session_store",
    "transcript_supported",
)

__all__ = [
    "ADAPTERS",
    "Entry",
    "SessionHistory",
    "SessionSteer",
    "SteerError",
    "claude_code_folder",
    "claude_code_projects_path",
    "entries",
    "history",
    "opencode_session_store",
    "steer",
    "transcript_supported",
]


def history() -> SessionHistory:
    """The session history read from the engine's own store."""
    return SessionHistory(store=opencode_session_store())


def entries(session_id: str) -> list[Entry]:
    """The engine's account of one session, as entries, oldest first."""
    return transcript_entries(opencode_session_store(), session_id)


def steer(session_id: str, text: str) -> str:
    """Send the text to the running engine session and return its receipt; raise ``SteerError``."""
    return SessionSteer().steer(session_id=session_id, text=text)
