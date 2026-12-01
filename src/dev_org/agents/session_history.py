"""Session history: a read-only view of one engine session's transcript.

Issue #155 (layer 2 of the operator-insight vision): an operator wants to
drill into a specific delivery and see the engine's own history the way
they would run opencode manually. The engine's session store is opencode's
SQLite database; this service opens it read-only and renders one session's
messages (user text, assistant text, tool calls, reasoning) as a scrollable
transcript.

Design:

- The reader is a *view* service: it opens the store in read-only mode
  (``mode=ro``), never writes, and never connects to the engine through
  ACP — so the engine's stdio channel is never disturbed (a separate ACP
  connection to the same session would be the only other way, and ACP does
  not expose the transcript anyway).
- The task -> session mapping comes from the durable log's
  ``session.started`` event payload (``engine_session_id``), not from
  guessing. When the caller has only a session id, the reader renders that
  session directly.
- A rendering failure is reported honestly, never fabricated: an unknown
  session renders an empty transcript with a clear message, and a missing
  store renders nothing.
- Sensitive values (tool inputs under a secret key, embedded API keys or
  credentials) are redacted before any line is shown, so the transcript
  never exposes a raw secret.
- The reader serves only engines that expose a readable store; an engine
  without a transcript surface reports that as unavailable (never as an
  empty success), and the empty-result engine is the caller's explicit
  choice.

The renderer is pure and tested against a fake store; the SQLite reader is
a thin adapter over a connection object so tests can inject a double.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, cast


class Store(Protocol):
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


class SessionHistory:
    """Render one session's transcript as a readable, scrollable view.

    ``store`` is any read-only session store (the SQLite store, or a test
    double). ``render`` produces a list of lines, each prefixed with the
    speaker or part kind, so an operator sees what the engine actually did:
    the user prompt, the assistant's text, the tool calls and their inputs.
    """

    def __init__(self, *, store: Store) -> None:
        """Bind the reader to a session store."""
        self._store = store

    def render(self, session_id: str) -> list[str]:
        """The transcript lines for one session; empty when unknown.

        An unknown session renders one honest line (nothing fabricated);
        a known session renders its messages in order, with the assistant's
        text and tool calls unfolded from the parts table.
        """
        if not self._store.session_exists(session_id):
            return [f"dev-org session: no history for session {session_id}."]
        title = self._store.session_title(session_id)
        lines: list[str] = []
        if title:
            lines.append(f"session: {title}")
        lines.append(f"session id: {session_id}")
        # Parts belong to messages; group them once so an assistant message
        # with several parts is not re-rendered per part.
        by_message: dict[str, list[dict[str, object]]] = {}
        for part in self._store.parts(session_id):
            message_id = str(part.get("message_id") or "")
            by_message.setdefault(message_id, []).append(part)
        for message in self._store.messages(session_id):
            mtype = str(message["type"])
            data = self._load(message["data"])
            message_id = str(message.get("id") or "")
            if mtype == "user" and isinstance(data, dict):
                text = data.get("text")
                if isinstance(text, str) and text.strip():
                    lines.append(f"user> {redact(text.strip())}")
            elif mtype == "assistant":
                lines.extend(self._assistant_parts(by_message.get(message_id, [])))
            elif mtype == "system" and isinstance(data, dict):
                text = data.get("text")
                if isinstance(text, str) and text.strip():
                    lines.append(f"system> {cast('str', redact(text.strip()))[:200]}")
        return lines

    def _assistant_parts(self, parts: list[dict[str, object]]) -> list[str]:
        """The assistant's parts for one message: text and tool calls.

        Text parts become quoted lines; tool parts become a compact
        ``[tool:name] input`` line so the scrollback shows what the engine
        actually did.
        """
        lines: list[str] = []
        for part in parts:
            ptype = str(part["type"])
            data = self._load(part["data"])
            if not isinstance(data, dict):
                continue
            if ptype == "text":
                text = data.get("text")
                if isinstance(text, str) and text.strip():
                    lines.append(f"  {redact(text.strip())}")
            elif ptype == "reasoning":
                text = data.get("text")
                if isinstance(text, str) and text.strip():
                    lines.append(f"  [reasoning] {cast('str', redact(text.strip()))[:160]}")
            elif ptype == "tool":
                name = data.get("name")
                state = data.get("state")
                summary = ""
                input_value = state.get("input") if isinstance(state, dict) else None
                if isinstance(input_value, dict):
                    summary = _compact_tool_input(cast("dict[str, object]", redact(input_value)))
                lines.append(f"  [tool:{name}] {summary}".rstrip())
        return lines

    @staticmethod
    def _load(raw: object) -> object:
        """One message/part's JSON data; None when malformed."""
        if not isinstance(raw, str):
            return None
        try:
            return json.loads(raw)
        except ValueError:
            return None


#: How much of one tool input survives in the scrollback (keeps it scannable).
_TOOL_INPUT_LIMIT = 90

#: What a redacted value is replaced by; a reader never sees the raw secret.
_REDACTED = "[REDACTED]"

#: Dict keys whose value is a secret and is never shown in a transcript.
_SENSITIVE_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "access_token",
        "client_secret",
        "credential",
        "credentials",
        "token",
        "refresh_token",
        "session_key",
        "password",
        "passwd",
        "secret",
        "cookie",
        "authorization",
        "private_key",
        "auth",
    }
)

#: Secret shapes embedded in free text, masked before a transcript is shown.
_SECRET_IN_TEXT = (
    re.compile(r"(?i)\b(authorization|bearer)\s+[A-Za-z0-9._\-]+"),
    re.compile(r"(?i)\b(api[_-]?key|token|secret|password|passwd)\s*=\s*['\"]?[A-Za-z0-9._\-/+]+"),
    re.compile(r"(?i)\bsk-[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"openai-[A-Za-z0-9_\-]+"),
)


def redact(value: object) -> object:
    """Return a copy with any secret value or embedded secret removed.

    A dict key whose name is sensitive is replaced wholesale by
    ``[REDACTED]``; a string is scanned for secret shapes and each is masked;
    lists are redacted elementwise; other values pass through untouched. The
    result is what a transcript reader may show — never the raw secret.
    """
    if isinstance(value, dict):
        return {k: (_REDACTED if _is_sensitive(k) else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return _redact_text(value)
    return value


def _is_sensitive(key: object) -> bool:
    """Whether a dict key names a value that must never be shown."""
    return isinstance(key, str) and key.lower() in _SENSITIVE_KEYS


def _redact_text(text: str) -> str:
    """Mask every secret shape embedded in a piece of text."""
    masked = text
    for pattern in _SECRET_IN_TEXT:
        masked = pattern.sub(_REDACTED, masked)
    return masked


#: The engines whose own session store this reader can open read-only.
_TRANSCRIPT_ENGINES = ("acp",)


def transcript_supported(engine: str) -> bool:
    """Whether the named engine offers a transcript surface the reader reads.

    History is read from the engine's own store (ADR-DEV-015), which today
    only the OpenCode engine exposes in a form this reader understands; any
    other engine has no readable transcript and must report that as
    unavailable, never as an empty success.
    """
    return engine in _TRANSCRIPT_ENGINES


def opencode_store_path() -> Path:
    """The engine's own session database, under the local user state dir.

    The path lives with the engine surface that reads it (ADR-DEV-015), so
    the CLI never hardcodes an engine's storage location.
    """
    return Path.home() / ".local" / "share" / "opencode" / "opencode.db"


def opencode_session_store() -> SqliteSessionStore:
    """The engine's read-only session store (never written to)."""
    return SqliteSessionStore(opencode_store_path())


def _compact_tool_input(value: dict[str, object]) -> str:
    """A short, readable summary of one tool call's input.

    Long inputs (a whole file path or a big prompt) are truncated so the
    scrollback stays scannable; the id and kind of input survive.
    """
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= _TOOL_INPUT_LIMIT else text[:_TOOL_INPUT_LIMIT] + "..."


def _utc_now() -> str:
    """The current UTC time, ISO (used by the CLI for the header)."""
    return datetime.now(UTC).isoformat()


__all__ = [
    "SessionHistory",
    "SqliteSessionStore",
    "Store",
    "opencode_session_store",
    "opencode_store_path",
    "redact",
    "transcript_supported",
]
