"""SessionHistory: read-only transcript of one engine session (issue #155).

The reader renders the engine's own history — the user mandate, the
assistant's text, the tool calls — from a session store opened read-only.
The store is a protocol, so the renderer is proven against a fake store;
the SQLite adapter's read-only behaviour is proven against a scratch
database file. Nothing here ever connects to the engine through ACP.
"""

from __future__ import annotations

import ast
import json
import pathlib
import re
import sqlite3
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import service
from dev_org.agents import session_history, session_store
from dev_org.agents.session_history import (
    Entry,
    SessionHistory,
    transcript_entries,
    transcript_supported,
)
from dev_org.agents.session_store import SqliteSessionStore, opencode_store_path
from dev_org.loop_wiring import session_wiring
from dev_org.redaction import redact

if TYPE_CHECKING:
    import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent


class FakeStore:
    """A session store double: scripted existence, messages, and parts."""

    def __init__(
        self,
        *,
        exists: bool = True,
        title: str | None = "My delivery",
        messages: list[dict[str, object]] | None = None,
        parts: list[dict[str, object]] | None = None,
    ) -> None:
        """Script the store's answers."""
        self._exists = exists
        self._title = title
        self._messages = messages or []
        self._parts = parts or []

    def session_exists(self, session_id: str) -> bool:
        del session_id
        return self._exists

    def session_title(self, session_id: str) -> str | None:
        del session_id
        return self._title

    def messages(self, session_id: str) -> list[dict[str, object]]:
        del session_id
        return list(self._messages)

    def parts(self, session_id: str) -> list[dict[str, object]]:
        del session_id
        return list(self._parts)


def _msg(message_id: str, mtype: str, **data: object) -> dict[str, object]:
    """One message row as the store returns it."""
    return {"id": message_id, "type": mtype, "data": json.dumps(data)}


def _part(message_id: str, ptype: str, **data: object) -> dict[str, object]:
    """One part row as the store returns it."""
    return {"message_id": message_id, "type": ptype, "data": json.dumps(data)}


def _imported_modules(source: str) -> set[str]:
    """Every module a source file imports, by its top-level name."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add(str(node.module).split(".")[0])
    return found


def test_only_the_session_store_opens_the_engine_database() -> None:
    """The transcript never touches SQLite; the store file holds the reading, and the service uses it."""
    history = pathlib.Path(session_history.__file__).read_text(encoding="utf-8")
    store = pathlib.Path(session_store.__file__).read_text(encoding="utf-8")

    assert "sqlite3" not in _imported_modules(history)
    assert "sqlite3" in _imported_modules(store)
    moved = {"SessionReads", "SqliteSessionStore", "opencode_store_path", "opencode_session_store"}
    assert set(session_store.__all__) == moved
    assert {getattr(session_store, name).__module__ for name in moved} == {"dev_org.agents.session_store"}
    assert session_wiring.opencode_session_store is session_store.opencode_session_store


def test_the_session_commands_get_their_adapters_from_one_wiring() -> None:
    """The session, steer and transcript commands reach the engine only through the wiring (issue #3692)."""
    commands = pathlib.Path(session_wiring.__file__).parents[1] / "commands"
    for name in ("session.py", "steer.py", "transcript.py"):
        imported = _imported_names(pathlib.Path(commands / name).read_text(encoding="utf-8"))
        assert "dev_org.loop_wiring.session_wiring" in imported, name
        assert not {m for m in imported if m.startswith("dev_org.agents.session_")}, name


def _attributes_read(source: str) -> set[str]:
    """Every ``a.b`` attribute read in a source, written as ``a.b``."""
    reads = (node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Attribute))
    return {f"{node.value.id}.{node.attr}" for node in reads if isinstance(node.value, ast.Name)}


def test_the_session_commands_never_reach_an_adapter_through_the_service() -> None:
    """No session, steer or transcript command reads a session adapter off the service (issue #3692)."""
    commands = pathlib.Path(session_wiring.__file__).parents[1] / "commands"
    adapters = {f"service.{name}" for name in (*session_wiring.ADAPTERS, "transcript_entries")}
    for name in ("session.py", "steer.py", "transcript.py"):
        reads = _attributes_read((commands / name).read_text(encoding="utf-8"))
        assert not reads & adapters, name


def test_the_wiring_builds_history_entries_and_steer_from_the_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """The wiring opens the engine's own store for history and entries, and its steer (issue #3692)."""
    store = FakeStore(exists=False)
    sent: list[tuple[str, str]] = []

    class _Steer:
        def steer(self, *, session_id: str, text: str) -> str:
            sent.append((session_id, text))
            return "msg_1"

    monkeypatch.setattr(session_wiring, "opencode_session_store", lambda: store)
    monkeypatch.setattr(session_wiring, "SessionSteer", _Steer)

    assert session_wiring.history().render("ses_missing") == SessionHistory(store=store).render("ses_missing")
    assert session_wiring.entries("ses_missing") == []
    assert session_wiring.steer("ses_1", "hello") == "msg_1"
    assert sent == [("ses_1", "hello")]


def test_the_service_carries_no_session_adapter() -> None:
    """The service no longer imports or re-exports the engine's session adapters (issue #3692)."""
    imported = _imported_names(pathlib.Path(service.__file__).read_text(encoding="utf-8"))

    assert not {m for m in imported if m.startswith("dev_org.agents.session_")}
    assert not set(session_wiring.ADAPTERS) & set(service.__all__)


def _imported_names(source: str) -> set[str]:
    """Every module a source imports, with ``from a import b`` counted as ``a.b`` too."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add(str(node.module))
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


def test_the_guide_gives_the_reading_and_the_showing_one_line_each() -> None:
    """The folder's guide names both files, each with a job of its own."""
    guide = (ROOT / "src/dev_org/agents/AGENTS.md").read_text(encoding="utf-8")

    jobs = dict(re.findall(r"^- `(session_store|session_history)\.py`: (.+)$", guide, re.MULTILINE))

    assert "database" in jobs["session_store"]
    assert "transcript" in jobs["session_history"]
    assert "database" not in jobs["session_history"]


def test_an_unknown_session_renders_one_honest_line() -> None:
    """No session means no fabricated transcript, just a clear message."""
    history = SessionHistory(store=FakeStore(exists=False))

    lines = history.render("ses_missing")

    assert lines == ["dev-org session: no history for session ses_missing."]


def test_a_session_renders_its_mandate_and_text() -> None:
    """The user mandate and assistant text appear in the transcript."""
    store = FakeStore(
        title="GH-151 delivery engine model",
        messages=[
            _msg("m1", "user", text="Start task t-GH-151: fix the model"),
            _msg("m2", "assistant"),
            _msg("m3", "system", text="tool catalog changed"),
        ],
        parts=[_part("m2", "text", text="Let me explore the adapter.")],
    )
    history = SessionHistory(store=store)

    lines = history.render("ses_abc")

    assert lines[0] == "session: GH-151 delivery engine model"
    assert "session id: ses_abc" in lines
    assert "user> Start task t-GH-151: fix the model" in lines
    assert "  Let me explore the adapter." in lines
    assert "system> tool catalog changed" in lines


def test_tool_calls_and_reasoning_are_rendered_compactly(tmp_path) -> None:
    """The transcript shows what the engine did: tools and reasoning."""
    store = FakeStore(
        messages=[_msg("m1", "assistant"), _msg("m2", "assistant")],
        parts=[
            _part("m1", "reasoning", text="Let me check the adapter first."),
            _part(
                "m2",
                "tool",
                name="read",
                state={"input": {"path": str(tmp_path / "acp_adapter.py")}},
            ),
            _part("m2", "tool", name="grep", state={"input": {"pattern": "model"}}),
        ],
    )
    history = SessionHistory(store=store)

    lines = history.render("ses_abc")

    assert "  [reasoning] Let me check the adapter first." in lines
    assert any("[tool:read]" in line for line in lines)
    assert any("[tool:grep]" in line for line in lines)


def test_long_tool_input_is_truncated() -> None:
    """A long input stays scannable in the scrollback."""
    long_input = {"path": "/x/" + "y" * 200}
    store = FakeStore(
        messages=[_msg("m1", "assistant")],
        parts=[_part("m1", "tool", name="read", state={"input": long_input})],
    )
    history = SessionHistory(store=store)

    line = next(line for line in history.render("ses_abc") if "[tool:read]" in line)

    assert line.endswith("...")
    assert len(line) < 130


def test_parts_are_grouped_per_message_not_duplicated() -> None:
    """Two assistant messages with parts render each part exactly once."""
    store = FakeStore(
        messages=[_msg("m1", "assistant"), _msg("m2", "assistant")],
        parts=[
            _part("m1", "text", text="first step"),
            _part("m2", "text", text="second step"),
        ],
    )
    history = SessionHistory(store=store)

    lines = history.render("ses_abc")

    assert lines.count("  first step") == 1
    assert lines.count("  second step") == 1


def _recorded_session() -> FakeStore:
    """One recorded transcript touching every kind of message and part."""
    asked_at = {"created": 1766300000000}
    return FakeStore(
        title="GH-2341 session log",
        messages=[
            _msg("m1", "user", text=" Start task t-GH-2341:\n read the log ", time=asked_at),
            _msg("m2", "assistant", time={"created": 1766300001000}),
            {"id": "m3", "type": "user", "data": "not json"},
            _msg("m4", "user", text="   "),
            _msg("m5", "system", text="catalog " + "z" * 250),
            _msg("m6", "user", text="Please add a test, password=hunter2"),
            _msg("m7", "assistant"),
            _msg("m8", "compaction", text="ignored"),
        ],
        parts=[
            _part("m2", "reasoning", text="Check the adapter first.", time={"created": 1766300002000}),
            _part("m2", "text", text="I will read it.\n Then edit."),
            _part("m2", "text", text="  "),
            _part("m2", "tool", name="read", state={"input": {"path": "/src/a.py", "token": "abc"}}),
            _part("m2", "tool", name="bash", state={"input": {"command": "uv run pytest -q"}}),
            {"message_id": "m2", "type": "tool", "data": "broken"},
            _part("m7", "tool", name="todo", state="done"),
            _part("m7", "tool", state={"input": {"content": "x"}}),
            _part("m7", "step-start"),
            _part("m7", "reasoning", text="r" * 200),
            _part("orphan", "text", text="never shown"),
        ],
    )


def test_a_recorded_session_renders_exactly_this_log() -> None:
    """The full rendered text of one recorded transcript is pinned line by line."""
    lines = SessionHistory(store=_recorded_session()).render("ses_pin")

    assert lines == [
        "session: GH-2341 session log",
        "session id: ses_pin",
        "user> Start task t-GH-2341:\n read the log",
        "  [reasoning] Check the adapter first.",
        "  I will read it.\n Then edit.",
        '  [tool:read] {"path": "/src/a.py", "token": "[REDACTED]"}',
        '  [tool:bash] {"command": "uv run pytest -q"}',
        "system> catalog " + "z" * 192,
        "user> Please add a test, [REDACTED]",
        "  [tool:todo]",
        '  [tool:None] {"content": "x"}',
        "  [reasoning] " + "r" * 160,
    ]


def test_a_recorded_session_gives_exactly_these_entries() -> None:
    """The engine's account of the same transcript is pinned entry by entry."""
    first = datetime(2025, 12, 21, 6, 53, 20, tzinfo=UTC)
    reply = datetime(2025, 12, 21, 6, 53, 21, tzinfo=UTC)
    thought = datetime(2025, 12, 21, 6, 53, 22, tzinfo=UTC)

    entries = transcript_entries(_recorded_session(), "ses_pin")

    assert entries == [
        Entry(at=first, kind="asked", text="Start task t-GH-2341: read the log"),
        Entry(at=thought, kind="thinks", text="Check the adapter first."),
        Entry(at=reply, kind="says", text="I will read it. Then edit."),
        Entry(at=reply, kind="does", text="read /src/a.py"),
        Entry(at=reply, kind="does", text="uv run pytest -q"),
        Entry(at=None, kind="you", text="Please add a test, [REDACTED]"),
        Entry(at=None, kind="does", text="todo"),
        Entry(at=None, kind="does", text="tool"),
        Entry(at=None, kind="thinks", text="r" * 200),
    ]


def test_an_unknown_session_gives_no_entries() -> None:
    """A session the store does not hold has no account at all."""
    assert transcript_entries(FakeStore(exists=False), "ses_missing") == []


def test_the_sqlite_store_opens_read_only(tmp_path) -> None:
    """The SQLite adapter reads a scratch database without writing to it.

    The connection uses ``mode=ro``: nothing in the reader can modify the
    engine's own store. A scratch database is created, filled with one
    session, and the reader renders it; the file's mtime does not change,
    which is the read-only proof.
    """
    db = tmp_path / "opencode.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE session_v2 (id TEXT PRIMARY KEY, title TEXT)")
    conn.execute(
        "CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT, "
        "type TEXT, seq INTEGER, data TEXT)"
    )
    conn.execute(
        "CREATE TABLE session_part (message_id TEXT, session_id TEXT, ordinal INTEGER, type TEXT, data TEXT)"
    )
    conn.execute("INSERT INTO session_v2 (id, title) VALUES ('ses_x', 'scratch session')")
    conn.execute(
        "INSERT INTO session_message (id, session_id, type, seq, data) VALUES ('m1', 'ses_x', 'user', 0, ?)",
        (json.dumps({"text": "do the thing"}),),
    )
    conn.commit()
    before = db.stat().st_mtime_ns
    conn.close()

    store = SqliteSessionStore(db)
    history = SessionHistory(store=store)
    lines = history.render("ses_x")

    assert any("do the thing" in line for line in lines)
    # The reader never wrote: the file is byte-identical (same size, mtime).
    assert db.stat().st_size > 0
    assert db.stat().st_mtime_ns == before
    assert store.session_exists("ses_x")
    assert not store.session_exists("ses_nope")


def test_a_missing_sqlite_store_renders_empty(tmp_path) -> None:
    """No database file means an empty store, never an error."""
    store = SqliteSessionStore(tmp_path / "missing.db")

    assert store.session_exists("ses_abc") is False
    assert store.messages("ses_abc") == []
    assert store.parts("ses_abc") == []


def test_redact_masks_sensitive_tool_input_values() -> None:
    """A tool input under a secret key is shown as redacted, never raw."""
    store = FakeStore(
        messages=[_msg("m1", "assistant")],
        parts=[
            _part(
                "m1",
                "tool",
                name="write",
                state={"input": {"path": "keys.env", "token": "sk-abc123", "other": "kept"}},
            )
        ],
    )
    history = SessionHistory(store=store)

    line = next(line for line in history.render("ses_abc") if "[tool:write]" in line)

    assert "[REDACTED]" in line
    assert "sk-abc123" not in line
    assert "kept" in line
    assert "keys.env" in line


def test_redact_masks_embedded_secrets_in_prompt_text() -> None:
    """Prompt text with an embedded credential has the secret masked."""
    store = FakeStore(
        messages=[_msg("m1", "user", text="Please call the API with api_key=sk-abcdef1234567890 now")]
    )
    history = SessionHistory(store=store)

    line = next(line for line in history.render("ses_abc") if line.startswith("user>"))

    assert "sk-abcdef1234567890" not in line
    assert "[REDACTED]" in line


def test_redact_preserves_non_sensitive_values() -> None:
    """Ordinary prompts and inputs pass through redaction untouched."""
    source = {"path": "src/dev_org/cli.py", "pattern": "session", "nested": ["a", "b"]}

    assert redact(source) == source
    assert redact("fix the failing test") == "fix the failing test"


def test_redact_masks_a_known_sensitive_key() -> None:
    """A whole dict value under a sensitive key is replaced by the marker."""
    assert redact({"input": {"password": "hunter2", "note": "keep"}}) == {
        "input": {"password": "[REDACTED]", "note": "keep"}
    }


def test_only_the_transcript_capable_engine_reports_a_readable_transcript() -> None:
    """A second engine with no transcript surface is unavailable, not empty."""
    assert transcript_supported("acp") is True
    assert transcript_supported("claude_code") is False
    assert transcript_supported("codex") is False
    assert transcript_supported("http") is False


def test_the_store_path_lives_on_the_engine_surface() -> None:
    """The opencode store path is under the local user state, not in the CLI."""
    path = opencode_store_path()

    assert path.name == "opencode.db"
    assert path.parent.name == "opencode"
    assert ".local" in {p.name for p in path.parents}


def test_the_cli_does_not_hardcode_the_engine_database_path() -> None:
    """The engine store path comes from the adapter, never from the CLI text."""
    cli_source = (ROOT / "src/dev_org/cli.py").read_text(encoding="utf-8")

    assert "opencode.db" not in cli_source
    assert "user/local" not in cli_source.lower()
