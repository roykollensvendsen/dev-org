"""A client that is not the hub reads the log only through the hub (CLI-R40, issue #6540).

Each test writes a log on the "hub" side, serves it over a real Unix socket
the way ``dev-org api serve`` does, and runs ``dev-org log`` as a session:
a session token and no store address. The session's store opener raises,
so a test passes only if the log came through the socket.
"""

from __future__ import annotations

import shutil
import tempfile
import threading
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.observe.log.log import make_record
from dev_org.entries.api.rest.service import RestService
from dev_org.entries.api.rest.socket_server import LocalApiServer
from dev_org.entries.commands import api as api_command
from dev_org.entries.commands import log as log_command
from dev_org.foundation.policy.engine import PolicyEngine
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.support import issued_tokens
from dev_org.service.journal.sinks import records
from dev_org.service.journal.sinks.records import log_store

if TYPE_CHECKING:
    from collections.abc import Iterator

#: The header's first two lines name the moment of reading, which differs per run.
_HEADER = 2


@pytest.fixture
def folder(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A short state folder (socket paths are length-limited) holding a log of three events."""
    place = Path(tempfile.mkdtemp(prefix="dlog", dir="/tmp"))
    for name in ("DEVORG_PG_DSN", "DEVORG_NODE_TOKEN", "DEVORG_SESSION_TOKEN", "DEVORG_CTRL_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DEVORG_STATE_DIR", str(place))
    monkeypatch.setenv("DEVORG_LOG_DIR", str(place / "hub-log"))
    monkeypatch.setattr(records, "durable_event_sink", lambda: None)
    store = log_store()
    payload = {"reason": "depends_on_open_issue", "detail": {"issues": [12]}}
    for issue, when in (
        (7, "2026-12-02T08:31:00Z"),
        (8, "2026-12-02T08:40:00Z"),
        (7, "2026-12-02T09:05:00Z"),
    ):
        store.append(make_record("delivery.refused", "example/shop", payload, issue=issue, occurred_at=when))
    try:
        yield place
    finally:
        shutil.rmtree(place, ignore_errors=True)


@pytest.fixture
def hub(folder: Path) -> Iterator[Path]:
    """The hub's socket, serving the log with the reader ``dev-org api serve`` wires in."""
    rest = RestService(
        store=InMemoryStore(),
        policy=PolicyEngine(version="1.0", rules=[]),
        ledger=folder / "issued-tokens.jsonl",
        log_records=api_command.log_records,
    )
    server = LocalApiServer(folder / "api.sock", rest)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield folder / "api.sock"
    finally:
        server.shutdown()
        server.server_close()


def _as_session(monkeypatch: pytest.MonkeyPatch, token: str) -> None:
    """Become a session: a token, no store address, and a store that may not be opened."""
    monkeypatch.setenv("DEVORG_SESSION_TOKEN", token)

    def refuse(*_args: object, **_kwargs: object) -> None:
        msg = "a session opened the log store"
        raise AssertionError(msg)

    monkeypatch.setattr(log_command, "log_store", refuse)


@pytest.mark.usefixtures("hub")
def test_a_session_prints_the_hubs_page_through_the_socket(
    folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: the session prints the hub's lines, a page at a time, without the store."""
    assert cli.main(["log"]) == 0
    on_hub = capsys.readouterr().out.splitlines()
    assert any("GH-8" in line or "#8" in line for line in on_hub)
    _as_session(monkeypatch, issued_tokens.issue("session", "s-1", path=folder / "issued-tokens.jsonl"))
    monkeypatch.setattr(log_command, "HUB_PAGE", 2)  # three events take two pages
    assert cli.main(["log"]) == 0
    on_client = capsys.readouterr().out.splitlines()
    assert on_client[_HEADER:] == on_hub[_HEADER:]
    assert len(on_client) == len(on_hub)


@pytest.mark.usefixtures("hub")
def test_a_session_prints_the_hubs_json_lines(
    folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1, in ``--json``: the same records, in the same order, for one issue."""
    assert cli.main(["log", "7", "--json"]) == 0
    on_hub = capsys.readouterr().out
    _as_session(monkeypatch, issued_tokens.issue("session", "s-1", path=folder / "issued-tokens.jsonl"))
    assert cli.main(["log", "7", "--json"]) == 0
    assert capsys.readouterr().out == on_hub
    assert on_hub.count("\n") == 2


def test_an_unreachable_socket_names_it_and_exits_3(
    folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: no hub is serving, so the error's why: names the socket, exit 3, no log."""
    _as_session(monkeypatch, "any-token")
    assert cli.main(["log"]) == 3
    captured = capsys.readouterr()
    assert captured.out == ""
    why = [line for line in captured.err.splitlines() if line.lstrip().startswith("why:")]
    assert why
    assert str(folder / "api.sock") in why[0]


@pytest.mark.usefixtures("hub")
def test_a_refused_token_exits_4_and_shows_no_event(
    folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 3: a token the hub did not issue is refused with exit 4 and no event."""
    issued_tokens.issue("session", "s-1", path=folder / "issued-tokens.jsonl")
    _as_session(monkeypatch, "not-an-issued-token")
    assert cli.main(["log"]) == 4
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error: the hub refused to show the log" in captured.err
    assert "depends on" not in captured.err
