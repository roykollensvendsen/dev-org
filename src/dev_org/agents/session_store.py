"""Session store: the OpenCode engine's own database, read and never written.

The engine keeps each session's messages and parts in a SQLite database. This
module finds that database, opens it read-only (``mode=ro``) and hands back
plain rows, so the engine is never disturbed (ADR-DEV-015). It masks nothing
and draws nothing: turning rows into a transcript with its secrets hidden is
``session_history``'s job.

``SessionReads`` is the contract the transcript needs, so a test can stand in
for the database.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Protocol


class SessionReads(Protocol):
    """The read-only session store the reader needs (testable)."""

    def session_exists(self, session_id: str) -> bool:
        """Whether a session with this id exists in the store."""

    def session_title(self, session_id: str) -> str | None:
        """The session's title, or None when unknown."""

    def messages(self, session_id: str) -> list[dict[str, object]]:
        """Every message for the session, oldest first."""

    def parts(self, session_id: str) -> list[dict[str, object]]:
        """Every part for the session, oldest first."""


class SqliteSessionStore:
    """The engine's session store, opened read-only (never disturbed).

    ``path`` is the opencode SQLite database (``opencode.db``). The
    connection is opened with ``mode=ro`` so nothing here can write to the
    engine's own store; a missing database yields an empty store instead of
    an error, so the view degrades honestly.
    """

    def __init__(self, path: Path) -> None:
        """Bind the store to the database path (read-only, on first read)."""
        self._path = path
        self._conn: sqlite3.Connection | None = None

    def _connect(self) -> sqlite3.Connection | None:
        """Open the store read-only; None when the database is missing."""
        if self._conn is not None:
            return self._conn
        if not self._path.exists():
            return None
        try:
            self._conn = sqlite3.connect(f"file:{self._path}?mode=ro", uri=True)
        except sqlite3.Error:
            return None
        return self._conn

    def session_exists(self, session_id: str) -> bool:
        """Whether a session with this id is in the store."""
        conn = self._connect()
        if conn is None:
            return False
        row = conn.execute("SELECT 1 FROM session_v2 WHERE id = ? LIMIT 1", (session_id,)).fetchone()
        return row is not None

    def session_title(self, session_id: str) -> str | None:
        """The session's title, or None when unknown."""
        conn = self._connect()
        if conn is None:
            return None
        row = conn.execute("SELECT title FROM session_v2 WHERE id = ? LIMIT 1", (session_id,)).fetchone()
        return str(row[0]) if row else None

    def messages(self, session_id: str) -> list[dict[str, object]]:
        """Every message for the session, oldest first (id + type + data)."""
        conn = self._connect()
        if conn is None:
            return []
        rows = conn.execute(
            "SELECT id, type, data FROM session_message WHERE session_id = ? ORDER BY seq ASC",
            (session_id,),
        ).fetchall()
        return [{"id": str(r[0]), "type": str(r[1]), "data": r[2]} for r in rows]

    def parts(self, session_id: str) -> list[dict[str, object]]:
        """Every part for the session, oldest first (message + type + data)."""
        conn = self._connect()
        if conn is None:
            return []
        rows = conn.execute(
            "SELECT message_id, type, data FROM session_part WHERE session_id = ? ORDER BY ordinal ASC",
            (session_id,),
        ).fetchall()
        return [{"message_id": str(r[0]), "type": str(r[1]), "data": r[2]} for r in rows]


def opencode_store_path() -> Path:
    """The engine's own session database, under the local user state dir.

    The path lives with the engine surface that reads it (ADR-DEV-015), so
    the CLI never hardcodes an engine's storage location.
    """
    return Path.home() / ".local" / "share" / "opencode" / "opencode.db"


def opencode_session_store() -> SqliteSessionStore:
    """The engine's read-only session store (never written to)."""
    return SqliteSessionStore(opencode_store_path())


__all__ = [
    "SessionReads",
    "SqliteSessionStore",
    "opencode_session_store",
    "opencode_store_path",
]
