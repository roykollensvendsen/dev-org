"""``dev-org say`` records ``said`` only once the engine took the words (issue #6875, DEL-R44).

A test engine here is a real HTTP server on this machine, shaped like
OpenCode's steering endpoint. It takes the words, refuses them, or does not
answer within the steer's time limit. The command runs as typed, through the
real steering adapter, against a log kept in memory.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, ClassVar

import pytest

from dev_org import cli
from dev_org.adapters.agents.session_steer import SessionSteer
from dev_org.entries.cli import durable_store
from dev_org.entries.commands import status as status_module
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.service.delivery import steer

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

WORDS = "Keep the currency symbol in front of the amount."
NOW = datetime(2027, 1, 2, 9, 31, tzinfo=UTC)
#: The steer's time limit in these tests, in seconds.
LIMIT = 0.5


def _log() -> InMemoryStore:
    """Issue 13 runs an attempt whose engine session is ``ses-13``."""
    store = InMemoryStore()
    store.save_task(Task(id="t-GH-13", organization_id="o-1", project_id="p-1", external_id="13", title=""))
    store.save_attempt(Attempt(id="a-13", task_id="t-GH-13", started_at=NOW - timedelta(minutes=5)))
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


def _said(store: InMemoryStore) -> list[Event]:
    """The ``said`` events on issue 13's timeline."""
    return [e for e in store.events_for_task("t-GH-13") if e.event_type == "operator.said"]


class _Engine(BaseHTTPRequestHandler):
    """The test engine: records each request, then takes, refuses or keeps silent."""

    mode: ClassVar[str] = "take"
    requests: ClassVar[list[tuple[str, str, dict[str, object]]]] = []
    said_before_answer: ClassVar[list[int]] = []
    store: ClassVar[InMemoryStore | None] = None
    release: ClassVar[threading.Event] = threading.Event()

    def do_POST(self) -> None:
        """One steer arrives."""
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).requests.append(("POST", self.path, body))
        if self.store is not None:
            type(self).said_before_answer.append(len(_said(self.store)))
        if self.mode == "silent":
            self.release.wait(10)
            return
        if self.mode == "refuse":
            self._answer(409, {"message": "the session is not running"})
            return
        self._answer(200, {"data": {"id": "msg-7"}})

    def do_GET(self) -> None:
        """Any other call is recorded too, so a test sees it was made."""
        type(self).requests.append(("GET", self.path, {}))
        self._answer(404, {})

    def _answer(self, status: int, answer: Mapping[str, object]) -> None:
        data = json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - the base class's name
        """Keep the test output quiet."""
        del format, args


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[InMemoryStore]:
    """Serve the test engine, point the steering adapter at it, and yield issue 13's log."""
    store = _log()
    _Engine.mode, _Engine.store = "take", store
    _Engine.requests, _Engine.said_before_answer = [], []
    _Engine.release = threading.Event()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Engine)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    registration = tmp_path / "service.json"
    url = f"http://127.0.0.1:{server.server_address[1]}"
    registration.write_text(json.dumps({"url": url, "password": "pw"}), encoding="utf-8")
    monkeypatch.setattr(steer, "SessionSteer", lambda: SessionSteer(service_file=registration, timeout=LIMIT))
    monkeypatch.setattr(durable_store, "open_store", lambda: store)
    monkeypatch.delenv("DEVORG_SESSION_TOKEN", raising=False)
    monkeypatch.setattr(status_module, "issue_now", lambda _n: status_module.IssueNow(lines=[], needs_you=0))
    try:
        yield store
    finally:
        _Engine.release.set()
        server.shutdown()
        server.server_close()


def test_one_said_is_written_after_the_engine_took_the_words(engine: InMemoryStore) -> None:
    """Criterion 1: the engine answers with its receipt; then, and only then, one ``said`` is written."""
    assert cli.main(["say", "13", WORDS]) == 0

    said = _said(engine)
    assert len(said) == 1
    assert said[0].payload == {"text": WORDS, "session": "ses-13", "message_id": "msg-7"}
    assert _Engine.said_before_answer == [0]


@pytest.mark.parametrize(
    ("mode", "cause"),
    [("refuse", "the session is not running"), ("silent", f"the engine did not answer within {LIMIT:g}s")],
)
def test_a_refusing_or_silent_engine_leaves_no_said_and_exits_1(
    engine: InMemoryStore, capsys: pytest.CaptureFixture[str], mode: str, cause: str
) -> None:
    """Criterion 2: no receipt, no ``said``; the command exits 1 with the engine's cause on ``why:``."""
    _Engine.mode = mode

    assert cli.main(["say", "13", WORDS]) == 1

    assert _said(engine) == []
    err = " ".join(capsys.readouterr().err.split())
    assert "the engine did not take your words, so nothing was said" in err
    assert cause in err.partition("why:")[2]


def test_the_words_go_through_the_steering_channel_and_start_nothing(engine: InMemoryStore) -> None:
    """Criterion 3: one steer into the running session; no prompt, session or other call is made."""
    assert cli.main(["say", "13", WORDS]) == 0

    assert _Engine.requests == [
        ("POST", "/api/session/ses-13/synthetic", {"text": WORDS, "delivery": "steer"})
    ]
    assert [e.event_type for e in engine.events_for_task("t-GH-13")] == ["session.started", "operator.said"]
