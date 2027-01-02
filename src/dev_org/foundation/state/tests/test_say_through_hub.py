"""``dev-org say`` on a client that is not the hub hands the words to the hub (CLI-R40, issue #6567).

Each test serves the hub's socket in a short temporary folder, with the same
``say_on_hub`` that ``dev-org api serve`` passes in. The log store opener
raises on the test's own thread, where the client runs, and answers only on
the socket's thread, where the hub runs: a test passes only if the words went
through the hub.
"""

from __future__ import annotations

import shutil
import tempfile
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.entries.api.rest.service import RestService
from dev_org.entries.api.rest.socket_server import LocalApiServer
from dev_org.entries.cli import durable_store
from dev_org.entries.commands import answer as answer_module
from dev_org.entries.commands import status as status_module
from dev_org.foundation.policy.engine import PolicyEngine
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.support import issued_tokens

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

WORDS = "Keep the currency symbol in front of the amount."
NOW = datetime(2027, 1, 1, 9, 31, tzinfo=UTC).astimezone()
ISSUE_LINES = ["#13 Prices show two decimals everywhere", "  running  seen 20s ago"]


def _hub_log() -> InMemoryStore:
    """Issue 13 runs an attempt with an engine session; issue 15 has nothing running."""
    store = InMemoryStore()
    for number in ("13", "15"):
        store.save_task(
            Task(id=f"t-GH-{number}", organization_id="o-1", project_id="p-1", external_id=number, title="")
        )
    store.save_attempt(Attempt(id="a-13", task_id="t-GH-13", started_at=NOW - timedelta(minutes=15)))
    store.append_event(
        Event(
            id="ev-started-13",
            event_type="session.started",
            organization_id="o-1",
            project_id="p-1",
            task_id="t-GH-13",
            attempt_id="a-13",
            source="acp",
            occurred_at=NOW,
            recorded_at=NOW,
            payload={"engine_session_id": "ses-13"},
        )
    )
    return store


class _Hub:
    """What the hub did: the words its engine session took, and its log."""

    def __init__(self, store: InMemoryStore) -> None:
        """Nothing sent yet."""
        self.store = store
        self.sent: list[tuple[str, str]] = []

    def open_store(self) -> InMemoryStore:
        """The hub's log, on the hub's own thread only; the client may never open it."""
        if threading.current_thread() is threading.main_thread():
            msg = "the client opened the log store"
            raise AssertionError(msg)
        return self.store

    def send(self, session_id: str, text: str, number: str, record: Callable[[str], None]) -> None:
        """The engine session takes the words, and answers with its receipt."""
        del number
        self.sent.append((session_id, text))
        record(f"msg-{len(self.sent)}")

    def said(self) -> list[str]:
        """The words recorded as said on issue 13's timeline."""
        return [
            str(e.payload["text"])
            for e in self.store.events_for_task("t-GH-13")
            if e.event_type == "operator.said"
        ]


def _client(monkeypatch: pytest.MonkeyPatch, folder: Path, token: str) -> None:
    """Make this process a client: a session token, no store address, no hub token."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(folder))
    for name in ("DEVORG_PG_DSN", "DEVORG_CTRL_TOKEN", "DEVORG_NODE_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DEVORG_SESSION_TOKEN", token)


@pytest.fixture
def hub(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[_Hub, Path]]:
    """The hub's socket served with the hub's own say; yields the hub and its token ledger."""
    folder = Path(tempfile.mkdtemp(prefix="dsay", dir="/tmp"))  # short: socket paths are length-limited
    ledger = folder / "issued-tokens.jsonl"
    hub = _Hub(_hub_log())
    monkeypatch.setattr(durable_store, "open_store", hub.open_store)
    monkeypatch.setattr(answer_module, "_send", hub.send)
    monkeypatch.setattr(answer_module, "_now", lambda: NOW)
    monkeypatch.setattr(
        status_module, "issue_now", lambda _n: status_module.IssueNow(lines=ISSUE_LINES, needs_you=0)
    )
    rest = RestService(
        store=hub.store,
        policy=PolicyEngine(version="1.0", rules=[]),
        ledger=ledger,
        say_words=answer_module.say_on_hub,
    )
    server = LocalApiServer(folder / "api.sock", rest)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield hub, folder
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(folder, ignore_errors=True)


def test_a_client_says_through_the_hub_and_prints_the_issue(
    hub: tuple[_Hub, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: the words reach the hub's engine session; the client prints what was done and the issue."""
    state, folder = hub
    _client(monkeypatch, folder, issued_tokens.issue("session", "s-1", path=folder / "issued-tokens.jsonl"))

    assert cli.main(["say", "13", WORDS]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("said to #13 at ")
    assert lines[1:] == [*ISSUE_LINES, "  the session has your words:", f'  "{WORDS}"']
    assert state.sent == [("ses-13", WORDS)]
    assert state.said() == [WORDS]


def test_the_hubs_refusal_comes_back_with_its_exit_code(
    hub: tuple[_Hub, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: words for an issue with nothing running are refused as on the hub, exit 1."""
    state, folder = hub
    _client(monkeypatch, folder, issued_tokens.issue("session", "s-1", path=folder / "issued-tokens.jsonl"))

    assert cli.main(["say", "15", WORDS]) == 1

    assert "nothing runs on #15" in capsys.readouterr().err
    assert state.sent == []


def test_an_unreachable_hub_changes_nothing_names_it_and_exits_3(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: no socket answers; the why: line names the hub's socket, and nothing is said."""
    hub = _Hub(_hub_log())
    monkeypatch.setattr(durable_store, "open_store", hub.open_store)
    folder = Path(tempfile.mkdtemp(prefix="dsay", dir="/tmp"))
    try:
        _client(monkeypatch, folder, "a-session-token")
        assert cli.main(["say", "13", WORDS]) == 3
    finally:
        shutil.rmtree(folder, ignore_errors=True)

    err = " ".join(capsys.readouterr().err.split())
    assert f"why: the hub's socket {folder / 'api.sock'} cannot be reached" in err
    assert hub.said() == []


@pytest.mark.parametrize("ended", [False, True], ids=["revoked", "ended"])
def test_a_refused_or_ended_token_exits_4(
    hub: tuple[_Hub, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    ended: bool,
) -> None:
    """Criterion 2: a token the hub revoked, or whose time has run out (CLI-R41), exits 4 and says nothing."""
    state, folder = hub
    ledger = folder / "issued-tokens.jsonl"
    ttl = timedelta(seconds=-1) if ended else timedelta(days=1)
    token = issued_tokens.issue("session", "s-1", ttl=ttl, path=ledger)
    if not ended:
        issued_tokens.revoke("s-1", path=ledger)
    _client(monkeypatch, folder, token)

    assert cli.main(["say", "13", WORDS]) == 4

    assert "the hub refused your words" in capsys.readouterr().err
    assert state.sent == []
    assert state.said() == []
