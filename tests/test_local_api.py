"""The local API: a session outside the hub reads and sends over a Unix socket (issue #294).

Each test serves :class:`RestService` over a real Unix socket in a short
temporary folder, and checks the socket's mode, the token gate on every
route, the hub-only ``dev-org api serve``, and that a session-profile caller
succeeds with no database address and without opening the store.
"""

from __future__ import annotations

import argparse
import shutil
import stat
import tempfile
import threading
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org.entries.api.rest.service import RestService
from dev_org.entries.api.rest.socket_server import LocalApiServer
from dev_org.entries.cli import durable_store
from dev_org.entries.commands import api as api_command
from dev_org.foundation.policy.engine import PolicyEngine
from dev_org.foundation.state.local_api_client import request
from dev_org.foundation.state.models import ClientSession, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.support import issued_tokens, profile

if TYPE_CHECKING:
    from collections.abc import Iterator


def _seed(store: InMemoryStore) -> None:
    """One task and two live sessions, a worker and a watcher."""
    store.save_task(
        Task(id="t-1", organization_id="o-1", project_id="p-1", external_id="1", title="task", priority="P1")
    )
    for session_id, role in (("sa", "worker"), ("sb", "watcher")):
        store.save_session(
            ClientSession(
                id=session_id,
                actor_id=f"{role}-agent",
                actor_type="agent",
                client_type="mcp",
                organization_id="o-1",
                project_id="p-1",
                role=role,
            )
        )


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Path, Path, InMemoryStore]]:
    """A RestService served on a real socket; yields (socket, token ledger, store)."""
    folder = Path(tempfile.mkdtemp(prefix="dapi", dir="/tmp"))  # short: socket paths are length-limited
    monkeypatch.setenv("DEVORG_STATE_DIR", str(folder))
    ledger = folder / "issued-tokens.jsonl"
    store = InMemoryStore()
    _seed(store)
    rest = RestService(store=store, policy=PolicyEngine(version="1.0", rules=[]), ledger=ledger)
    server = LocalApiServer(folder / "api.sock", rest)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield folder / "api.sock", ledger, store
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(folder, ignore_errors=True)


def test_the_socket_is_open_to_the_owner_only(served: tuple[Path, Path, InMemoryStore]) -> None:
    """Criterion 1: the listener's socket file is mode 0600."""
    sock, _, _ = served
    assert stat.S_ISSOCK(sock.stat().st_mode)
    assert stat.S_IMODE(sock.stat().st_mode) == 0o600


def test_api_serve_is_refused_outside_the_hub(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Criterion 1: a session-profile process may not serve the API, nor open the store."""
    ledger = tmp_path / "issued-tokens.jsonl"
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("DEVORG_PG_DSN", raising=False)
    monkeypatch.delenv("DEVORG_CTRL_TOKEN", raising=False)
    monkeypatch.delenv("DEVORG_NODE_TOKEN", raising=False)
    monkeypatch.setenv("DEVORG_SESSION_TOKEN", issued_tokens.issue("session", "s-1", path=ledger))
    monkeypatch.setattr(durable_store, "open_store", _store_forbidden)

    code = api_command.api(argparse.Namespace(action="serve", socket=str(tmp_path / "a.sock")))

    assert code == 1
    assert not (tmp_path / "a.sock").exists()


@pytest.mark.parametrize("route", ["events", "inbox", "send"])
@pytest.mark.parametrize("token", [None, "", "not-an-issued-token"])
def test_every_route_refuses_a_missing_or_wrong_token(
    served: tuple[Path, Path, InMemoryStore], route: str, token: str | None
) -> None:
    """Criterion 2: no route answers without an issued session token."""
    sock, ledger, store = served
    issued_tokens.issue("session", "s-1", path=ledger)  # a real token exists, but is not presented
    before = len(store.all_events())

    reply = request(sock, route, token, session_id="sb", task_id="t-1", to_address="watcher", text="hi")

    assert reply["ok"] is False
    assert reply.get("refused") is True
    assert len(store.all_events()) == before


def test_a_revoked_token_is_refused(served: tuple[Path, Path, InMemoryStore]) -> None:
    """Criterion 2: a token dev-org revoked opens nothing."""
    sock, ledger, _ = served
    token = issued_tokens.issue("session", "s-1", path=ledger)
    issued_tokens.revoke("s-1", path=ledger)

    assert request(sock, "events", token)["refused"] is True


def test_a_node_token_is_not_a_session_token(served: tuple[Path, Path, InMemoryStore]) -> None:
    """Criterion 2: only a session token is accepted, not some other issued kind."""
    sock, ledger, _ = served
    token = issued_tokens.issue("node", "n-1", path=ledger)

    assert request(sock, "inbox", token, session_id="sb")["refused"] is True


def _store_forbidden(*, read_only: bool = False) -> None:
    """Stands in for the database opener: a session must never call it."""
    msg = f"a session-profile process opened the database (read_only={read_only})"
    raise AssertionError(msg)


def test_a_session_reads_and_sends_with_no_database_address(
    served: tuple[Path, Path, InMemoryStore], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 3: a session-profile caller sends, then reads its inbox and events, store untouched."""
    sock, ledger, _ = served
    token = issued_tokens.issue("session", "s-1", path=ledger)
    monkeypatch.delenv("DEVORG_PG_DSN", raising=False)
    monkeypatch.delenv("DEVORG_CTRL_TOKEN", raising=False)
    monkeypatch.delenv("DEVORG_NODE_TOKEN", raising=False)
    monkeypatch.setenv("DEVORG_SESSION_TOKEN", token)
    monkeypatch.setattr(durable_store, "open_store", _store_forbidden)
    assert profile.resolve_profile() == "session"
    assert not profile.hub_credentialed()

    sent = request(sock, "send", token, task_id="t-1", from_role="worker", to_address="watcher", text="hello")
    inbox = request(sock, "inbox", token, session_id="sb")
    events = request(sock, "events", token, after_seq=0, limit=10)

    assert sent["ok"] is True, sent
    assert sent["result"]["payload"]["text"] == "hello"
    assert inbox["ok"] is True
    assert [row["payload"]["text"] for row in inbox["result"]] == ["hello"]
    assert events["ok"] is True
    assert any(row["payload"].get("text") == "hello" for row in events["result"])


def test_an_unknown_route_or_task_is_answered_not_crashed(served: tuple[Path, Path, InMemoryStore]) -> None:
    """A bad request gets a reason back, and the server keeps serving."""
    sock, ledger, _ = served
    token = issued_tokens.issue("session", "s-1", path=ledger)

    assert "unknown route" in request(sock, "drop", token)["error"]
    assert "no task" in request(sock, "send", token, task_id="t-404", to_address="watcher", text="x")["error"]
    assert request(sock, "events", token)["ok"] is True
