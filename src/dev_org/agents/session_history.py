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
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, cast

#: A session's parts, grouped under the id of the message each belongs to.
type _PartsByMessage = dict[str, list[dict[str, object]]]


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
        lines = self._heading(session_id)
        # Parts belong to messages; group them once so an assistant message
        # with several parts is not re-rendered per part.
        by_message = _parts_by_message(self._store.parts(session_id))
        for message in self._store.messages(session_id):
            lines.extend(self._message_lines(message, by_message))
        return lines

    def _heading(self, session_id: str) -> list[str]:
        """The lines a session's log opens with: its title when known, then its id."""
        title = self._store.session_title(session_id)
        named = [f"session: {title}"] if title else []
        return [*named, f"session id: {session_id}"]

    def _message_lines(self, message: dict[str, object], by_message: _PartsByMessage) -> list[str]:
        """The log lines one message gives: a user's or system's words, or an assistant's parts."""
        mtype = str(message["type"])
        if mtype == "assistant":
            return self._assistant_parts(by_message.get(str(message.get("id") or ""), []))
        text = _stripped_text(self._load(message["data"]))
        if text is None:
            return []
        if mtype == "user":
            return [f"user> {redact(text)}"]
        if mtype == "system":
            return [f"system> {cast('str', redact(text))[:200]}"]
        return []

    def _assistant_parts(self, parts: list[dict[str, object]]) -> list[str]:
        """The assistant's parts for one message: text and tool calls.

        Text parts become quoted lines; tool parts become a compact
        ``[tool:name] input`` line so the scrollback shows what the engine
        actually did.
        """
        lines = (self._assistant_part_line(part) for part in parts)
        return [line for line in lines if line is not None]

    def _assistant_part_line(self, part: dict[str, object]) -> str | None:
        """The one log line an assistant part gives, or None when it shows nothing."""
        data = self._load(part["data"])
        if not isinstance(data, dict):
            return None
        ptype = str(part["type"])
        if ptype == "tool":
            return _tool_line(data)
        text = _stripped_text(data)
        if text is None:
            return None
        if ptype == "text":
            return f"  {redact(text)}"
        if ptype == "reasoning":
            return f"  [reasoning] {cast('str', redact(text))[:160]}"
        return None

    @staticmethod
    def _load(raw: object) -> object:
        """One message/part's JSON data; None when malformed."""
        if not isinstance(raw, str):
            return None
        try:
            return json.loads(raw)
        except ValueError:
            return None


def _parts_by_message(parts: list[dict[str, object]]) -> _PartsByMessage:
    """Which parts belong to which message, so each message unfolds only its own."""
    by_message: _PartsByMessage = {}
    for part in parts:
        by_message.setdefault(str(part.get("message_id") or ""), []).append(part)
    return by_message


def _stripped_text(data: object) -> str | None:
    """The words a message or part carries, trimmed; None when it carries none."""
    text = data.get("text") if isinstance(data, dict) else None
    if not isinstance(text, str) or not text.strip():
        return None
    return text.strip()


def _tool_line(data: dict[str, object]) -> str:
    """A tool call as one log line: its name, then its masked input cut short."""
    state = data.get("state")
    input_value = state.get("input") if isinstance(state, dict) else None
    said = f"  [tool:{data.get('name')}]"
    if not isinstance(input_value, dict):
        return said
    return f"{said} {_compact_tool_input(cast('dict[str, object]', redact(input_value)))}"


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


# --------------------------------------------------------------------------
# The transcript's entries: the engine's account in the vocabulary's kinds
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    """One entry of the engine's account of an attempt (the vocabulary).

    ``kind`` is one of the five kinds the vocabulary names: ``says`` (the
    engine's own words), ``does`` (a tool call cut to one line), ``asked``
    (what dev-org asked of the engine), ``you`` (the operator's words) and
    ``thinks`` (the engine's private reasoning). ``at`` is the entry's
    moment, or None when the store holds none; ``text`` is already masked.
    """

    at: datetime | None
    kind: str
    text: str


#: The input fields a tool call is named by, in the order they are tried.
#: A ``does`` entry names what the tool touched — a path, a pattern, a
#: query, a URL, a command — and never the tool's content: a file's
#: content, an edit's strings and a tool's output never reach the page.
_TOOL_NAMING_FIELDS = ("path", "file", "pattern", "query", "url", "command")

#: Shapes masked whole by the strict reader: a token or a connection
#: string that is the secret itself.
_MASK_WHOLE = (
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}\b"),
    re.compile(r"(?i)\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|rediss?|amqps?)://\S+"),
    re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/:@]+@[^\s]+"),
)

#: Shapes whose name survives and whose value is masked by the strict
#: reader: a key-ish name with its value, and an environment assignment
#: whose value is never shown (CLI-R23).
_MASK_VALUE: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"(?i)\b(password|passwd|secret|token|api[_-]?key|access[_-]?key|secret[_-]?key"
            r"|private[_-]?key|client[_-]?secret|credential)(\s*[:=]\s*)['\"]?[A-Za-z0-9._\-/+]+"
        ),
        r"\1\2" + _REDACTED,
    ),
    (re.compile(r"(?<![A-Za-z0-9_])([A-Z][A-Z0-9_]{1,})=[^\s]*"), r"\1=" + _REDACTED),
)


def redact_strict(text: str) -> str:
    """Mask every secret, connection string and environment value in text.

    The transcript's gate (CLI-R23): whatever a source handed the view,
    nothing that looks like a password, token, key or connection string,
    and nothing that is the value of an environment variable, reaches the
    page; ``[REDACTED]`` stands in its place. The name of an environment
    assignment survives; its value does not.
    """
    masked = _redact_text(text)
    for pattern in _MASK_WHOLE:
        masked = pattern.sub(_REDACTED, masked)
    for pattern, replacement in _MASK_VALUE:
        masked = pattern.sub(replacement, masked)
    return masked


def _one_line(text: str) -> str:
    """Text cut to one line: every run of whitespace becomes one space."""
    return " ".join(text.split())


def _created_ms(data: object) -> int | None:
    """The ``time.created`` of a message or part, in milliseconds."""
    if not isinstance(data, dict):
        return None
    time_field = data.get("time")
    if not isinstance(time_field, dict):
        return None
    created = time_field.get("created")
    return created if isinstance(created, int) else None


def _moment(created_ms: int | None) -> datetime | None:
    """A millisecond moment as an aware UTC datetime; None when absent."""
    if created_ms is None:
        return None
    return datetime.fromtimestamp(created_ms / 1000, tz=UTC)


def _tool_summary(name: object, state: object) -> str:
    """A tool call cut to one line: its name and what it touched.

    A command tool is named by its command alone (the command speaks for
    itself); another tool by its name and the first naming field its input
    holds. The input's other fields — an edit's strings, a write's
    content — and the tool's output never enter the line (CLI-R23).
    """
    said = str(name) if name else "tool"
    if not isinstance(state, dict):
        return said
    input_value = state.get("input")
    if not isinstance(input_value, dict):
        return said
    for field in _TOOL_NAMING_FIELDS:
        value = input_value.get(field)
        if isinstance(value, str) and value.strip():
            text = _one_line(value.strip())
            return text if field == "command" else f"{said} {text}"
    return said


def _load_part(raw: object) -> object:
    """One message or part's JSON data; None when malformed."""
    if not isinstance(raw, str):
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _user_entry(message: dict[str, object], *, first_user: bool) -> Entry | None:
    """One user message as an entry: the mandate first, the operator's words after."""
    data = _load_part(message["data"])
    text = _stripped_text(data)
    if text is None:
        return None
    return Entry(
        at=_moment(_created_ms(data)),
        kind="asked" if first_user else "you",
        text=redact_strict(_one_line(text)),
    )


#: What an assistant part is called by its kind, for the parts that carry text.
_PART_TEXT_KINDS = {"text": "says", "reasoning": "thinks"}


def _part_entry(part: dict[str, object], message_at: datetime | None) -> Entry | None:
    """One assistant part as an entry: its words, its reasoning, or what it did."""
    ptype = str(part["type"])
    data = _load_part(part["data"])
    if not isinstance(data, dict):
        return None
    at = _moment(_created_ms(data)) or message_at
    if ptype in _PART_TEXT_KINDS:
        text = _stripped_text(data)
        if text is None:
            return None
        return Entry(at=at, kind=_PART_TEXT_KINDS[ptype], text=redact_strict(_one_line(text)))
    if ptype == "tool":
        summary = _one_line(_tool_summary(data.get("name"), data.get("state")))
        return Entry(at=at, kind="does", text=redact_strict(summary))
    return None


def transcript_entries(store: Store, session_id: str) -> list[Entry]:
    """The engine's account of one session, as entries, oldest first.

    The mapping is the vocabulary's five kinds. A user message is what
    dev-org asked of the engine (``asked``) while it is the session's
    first user message, and the operator's own words (``you``) after it:
    the mandate comes first, and everything the operator types into a
    running session follows it. An assistant text part is ``says``; a
    reasoning part is ``thinks``; a tool part is ``does``, cut to one
    line that names what the tool touched and never its content. Every
    text passes through :func:`redact_strict`.

    The read is scoped to this one session: a session belongs to one
    project, so no other project's transcript can appear (CLI-R23).
    """
    if not store.session_exists(session_id):
        return []
    by_message = _parts_by_message(store.parts(session_id))
    entries: list[Entry] = []
    for message in store.messages(session_id):
        mtype = str(message["type"])
        if mtype == "user":
            entry = _user_entry(message, first_user=not _mandate_seen(entries))
            entries.extend([entry] if entry is not None else [])
        elif mtype == "assistant":
            entries.extend(_assistant_entries(message, by_message))
    return entries


def _mandate_seen(entries: list[Entry]) -> bool:
    """Whether the mandate is already among the entries, so a later user message is the operator's."""
    return any(entry.kind == "asked" for entry in entries)


def _assistant_entries(message: dict[str, object], by_message: _PartsByMessage) -> list[Entry]:
    """The entries an assistant message's parts give; a part without its own moment takes the message's."""
    message_at = _moment(_created_ms(_load_part(message["data"])))
    found = (_part_entry(part, message_at) for part in by_message.get(str(message.get("id") or ""), []))
    return [entry for entry in found if entry is not None]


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


def claude_code_projects_path() -> Path:
    """Claude Code's own folder of session transcripts, one folder per workspace.

    Like the opencode store, the engine's storage location lives with the
    engine surface (ADR-DEV-015), so a command never hardcodes it.
    """
    return Path.home() / ".claude" / "projects"


def claude_code_folder(workspace: Path | str) -> str:
    """The folder Claude Code keeps a workspace's transcripts in (issue #1291).

    Claude Code derives the name from the workspace's absolute path: every
    ``/`` and every ``.`` becomes ``-``, so ``/home/x/.local/w`` is
    ``-home-x--local-w``.
    """
    return str(workspace).replace("/", "-").replace(".", "-")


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
    "Entry",
    "SessionHistory",
    "SqliteSessionStore",
    "Store",
    "claude_code_folder",
    "claude_code_projects_path",
    "opencode_session_store",
    "opencode_store_path",
    "redact",
    "redact_strict",
    "transcript_entries",
    "transcript_supported",
]
