"""The client sessions' SQL stays in its own file (issue #3111)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self, cast

import pytest

from dev_org.foundation.state import PostgresStore
from dev_org.foundation.state.models import ClientSession

if TYPE_CHECKING:
    from psycopg import Connection

STATE = Path(__file__).resolve().parents[5] / "src" / "dev_org" / "foundation" / "state"
PG = STATE / "pg"
TABLE = "devorg_sessions"
CREATION = f"CREATE TABLE IF NOT EXISTS {TABLE} ("


def _sessions_sql(source: str) -> list[str]:
    """The strings that name the sessions table, other than its creation."""
    strings = [
        node.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]
    return [text for text in strings if TABLE in text.replace(CREATION, "")]


def test_the_store_holds_no_sessions_sql_and_the_guide_names_the_new_file() -> None:
    store = (PG / "pg_store.py").read_text(encoding="utf-8")
    assert _sessions_sql(store) == [], (
        "put SQL for client sessions in src/dev_org/foundation/state/pg/pg_sessions.py"
    )
    assert _sessions_sql((PG / "pg_sessions.py").read_text(encoding="utf-8"))
    assert "- `pg/pg_sessions.py`:" in (STATE / "AGENTS.md").read_text(encoding="utf-8")


def test_only_the_sessions_table_creation_is_let_through() -> None:
    creation = f'A = "{CREATION}id TEXT)"\n'
    query = "SELECT data FROM devorg_sessions"
    assert _sessions_sql(creation) == []
    assert _sessions_sql(f'{creation}B = "{query}"\n') == [query]


class _Cursor:
    def __init__(self, conn: _Connection) -> None:
        self.conn = conn

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        self.conn.statements.append(sql)
        self.conn.params.append(params)


class _Connection:
    """A connection double that counts commits and rollbacks."""

    def __init__(self) -> None:
        self.statements: list[str] = []
        self.params: list[tuple[Any, ...]] = []
        self.commits = 0
        self.rollbacks = 0

    def cursor(self) -> _Cursor:
        return _Cursor(self)

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


def _session(session_id: str = "s-1") -> ClientSession:
    return ClientSession(
        id=session_id,
        actor_id="a-1",
        actor_type="agent",
        client_type="mcp",
        organization_id="o-1",
        project_id="p-1",
        role="builder",
    )


def _store() -> tuple[PostgresStore, _Connection]:
    conn = _Connection()
    return PostgresStore(cast("Connection[Any]", conn), read_only=True), conn


def test_a_session_saved_alone_commits_at_once() -> None:
    store, conn = _store()
    store.save_session(_session())
    assert conn.commits == 1
    assert TABLE in conn.statements[0]
    assert conn.params[0][0] == "s-1"


def test_a_session_saved_inside_atomic_commits_and_rolls_back_with_the_block() -> None:
    store, conn = _store()
    with store.atomic():
        store.save_session(_session())
        assert conn.commits == 0, "a save inside atomic() must leave the commit to the block"
    assert (conn.commits, conn.rollbacks) == (1, 0)

    store, conn = _store()
    with pytest.raises(_CrashError):
        _save_then_crash(store)
    assert (conn.commits, conn.rollbacks) == (0, 1)


class _CrashError(RuntimeError):
    """A crash inside the atomic block."""


def _save_then_crash(store: PostgresStore) -> None:
    with store.atomic():
        store.save_session(_session())
        raise _CrashError
