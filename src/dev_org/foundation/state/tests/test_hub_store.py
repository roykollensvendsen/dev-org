"""The hub's record store is opened in one place (issue #4219).

Every caller takes the store from ``dev_org.service.hosts.hub_store``: these tests pin the
opener's three answers with a fake connect, and that the four callers open the
store through it rather than connecting themselves.
"""

from __future__ import annotations

import ast
import pathlib

import psycopg
import pytest

from dev_org.foundation.state.pg.pg_store import PostgresStore
from dev_org.service.hosts import hub_store

SOURCE = pathlib.Path(__file__).resolve().parents[5] / "src" / "dev_org"

#: The callers that once opened the store each in their own way.
CALLERS = (
    "entries/cli/durable_store.py",
    "service/loop/service.py",
    "service/delivery/steer/__init__.py",
    "service/journal/sinks/records.py",
)
#: The lower callers, which keep no way of their own to reach the database.
LOWER = (
    "entries/cli/durable_store.py",
    "service/delivery/steer/__init__.py",
    "service/journal/sinks/records.py",
)


class _FakeStore:
    def __init__(self, conn: object, *, read_only: bool, reconnect: object) -> None:
        self.conn, self.read_only, self.reconnect = conn, read_only, reconnect


def _hub(monkeypatch: pytest.MonkeyPatch, *, credentialed: bool) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(hub_store, "hub_credentialed", lambda: credentialed)
    monkeypatch.setattr(hub_store, "require_hub_dsn", lambda: "a database address")
    monkeypatch.setattr(hub_store, "PostgresStore", _FakeStore)

    def connect(dsn: str) -> str:
        calls.append(dsn)
        return "a connection"

    monkeypatch.setattr(psycopg, "connect", connect)
    return calls


def test_a_machine_without_hub_credentials_gets_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """No hub credentials: None, and no connection is tried."""
    calls = _hub(monkeypatch, credentialed=False)
    assert hub_store.open_hub_store() is None
    assert hub_store.open_hub_store(read_only=True) is None
    assert calls == []


@pytest.mark.parametrize("error", [psycopg.OperationalError("down"), OSError("no route")])
def test_a_store_that_does_not_answer_gives_none(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    """A failed connection is the same None as no store at all."""
    _hub(monkeypatch, credentialed=True)

    def refuse(_dsn: str) -> object:
        raise error

    monkeypatch.setattr(psycopg, "connect", refuse)
    assert hub_store.open_hub_store() is None


def test_the_hub_gets_a_store_read_only_or_for_writing(monkeypatch: pytest.MonkeyPatch) -> None:
    """A hub that answers gets the store on its connection, as asked."""
    calls = _hub(monkeypatch, credentialed=True)
    reader = hub_store.open_hub_store(read_only=True)
    writer = hub_store.open_hub_store(reconnect=True)
    assert isinstance(reader, _FakeStore)
    assert isinstance(writer, _FakeStore)
    assert (reader.conn, reader.read_only, reader.reconnect) == ("a connection", True, None)
    assert (writer.read_only, callable(writer.reconnect)) == (False, True)
    assert calls == ["a database address", "a database address"]


def _imports(path: str) -> set[str]:
    """What the module imports when it runs; a name only for type hints is left out."""
    tree = ast.parse((SOURCE / path).read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        if isinstance(node, ast.ImportFrom) and node.module:
            found |= {f"{node.module}.{alias.name}" for alias in node.names}
    return found


def _opens_itself(path: str) -> bool:
    """Whether the module connects or builds the concrete store with its own hands."""
    source = (SOURCE / path).read_text(encoding="utf-8")
    return "psycopg.connect(" in source or "PostgresStore(" in source


def test_every_caller_opens_the_store_through_the_one_opener() -> None:
    """The four callers import the opener and neither connect nor build the store."""
    assert [p for p in CALLERS if "dev_org.service.hosts.hub_store.open_hub_store" not in _imports(p)] == []
    assert [p for p in CALLERS if _opens_itself(p)] == []


def test_the_lower_callers_import_neither_the_driver_nor_the_store() -> None:
    """Steer, the sink and the command door no longer import psycopg or PostgresStore."""
    concrete = {"psycopg", "dev_org.foundation.state.pg.pg_store.PostgresStore"}
    assert [p for p in LOWER if _imports(p) & concrete] == []


def test_the_real_store_class_is_what_the_opener_builds() -> None:
    """The opener builds the real store, so callers keep its narrow contracts."""
    assert vars(hub_store)["PostgresStore"] is PostgresStore
