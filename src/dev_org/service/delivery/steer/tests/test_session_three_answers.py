"""The session lookup gives three different answers, never one sentence for all (issue #5600).

CLI-R8 keeps "there is nothing", "it could not be read" and "you may not read
it" apart: a line on stdout with exit 0, an error with exit 3, and an error
with exit 4. The fakes stand in for the durable log's own store, one level
below the lookup, so ``dev-org session --task`` and ``dev-org steer`` run
their whole read path. One test lets the real database driver try a local port
that refuses it. No real engine or database is reached.
"""

from __future__ import annotations

import socket
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import psycopg
import pytest

from dev_org import cli
from dev_org.adapters.agents.protocol import ATTEMPT_ENV
from dev_org.foundation.state.models import Event
from dev_org.foundation.support import issued_tokens
from dev_org.service.delivery import steer
from dev_org.service.journal.follow import watch

if TYPE_CHECKING:
    from collections.abc import Iterator

TASK = "t-GH-5600"
IDENTITY = ["--actor", "roy", "--org", "o-1", "--project", "p-1"]
SESSION = ["session", "--task", TASK, *IDENTITY]
STEER = ["steer", "--task", TASK, "--text", "hello", *IDENTITY]


class _Connection:
    """A connection double that only remembers it was closed."""

    def close(self) -> None:
        """Nothing to release; the store is in memory."""


class _Store:
    """A durable store that answers with the given events, or fails every read."""

    def __init__(self, events: list[Event] | None) -> None:
        self.events = events

    def all_events(self) -> list[Event]:
        if self.events is None:
            refused = "the database refused the read"
            raise OSError(refused)
        return self.events

    def events_for_task(self, task_id: str) -> list[Event]:
        return [event for event in self.all_events() if event.task_id == task_id]


class _Engine:
    """An engine session double that records every text sent into it."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    def steer(self, *, session_id: str, text: str) -> str:
        self.sent.append(f"{session_id}:{text}")
        return "msg-1"


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> _Engine:
    """A proven operator ``roy`` on the hub, with an engine double in place of the real one."""
    double = _Engine()
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    monkeypatch.setenv(issued_tokens.OPERATOR_ENV, issued_tokens.issue("session", "ses-roy", actor_id="roy"))
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _command: None)
    monkeypatch.setattr(steer, "SessionSteer", lambda: double)
    return double


def _use_store(monkeypatch: pytest.MonkeyPatch, events: list[Event] | None) -> None:
    """Read the durable log from a store holding ``events``; None makes every read fail."""
    monkeypatch.setattr(watch, "_open_event_log", lambda: (_Connection(), _Store(events)))


def _started_in(project_id: str, engine: str = "acp") -> Event:
    """The task's ``session.started`` event, recorded in the given project by the given engine."""
    now = datetime.now(UTC)
    return Event(
        id="ev-5600",
        event_type="session.started",
        organization_id="o-1",
        project_id=project_id,
        task_id=TASK,
        source=engine,
        occurred_at=now,
        recorded_at=now,
        payload={"engine_session_id": "ses_5600"},
    )


def _run(capsys: pytest.CaptureFixture[str], argv: list[str]) -> tuple[int, str, str]:
    capsys.readouterr()
    code = cli.main(argv)
    shown = capsys.readouterr()
    return code, shown.out, shown.err


@pytest.mark.usefixtures("engine")
def test_a_readable_log_without_a_session_is_one_line_and_exit_0(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """There is nothing: one line on stdout saying no session is recorded, and exit 0."""
    _use_store(monkeypatch, [])
    assert _run(capsys, SESSION) == (0, f"no engine session recorded for task {TASK}.\n", "")


@pytest.mark.parametrize("argv", [SESSION, STEER], ids=["session", "steer"])
def test_an_unreachable_log_is_a_short_error_and_exit_3(
    engine: _Engine, argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """It could not be read: at most three lines whose ``why:`` names the log store, and exit 3."""
    _use_store(monkeypatch, None)
    code, out, err = _run(capsys, argv)
    assert (code, out) == (3, "")
    assert len(err.splitlines()) <= 3
    assert "why:  the durable log store is unreachable" in err
    assert engine.sent == []


@pytest.fixture
def refusals(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Point the hub at a local port nobody listens on; the driver's own refusals are kept here."""
    seen: list[str] = []
    connect = psycopg.connect

    def recording(dsn: str) -> psycopg.Connection:
        try:
            return connect(dsn)
        except psycopg.OperationalError as error:
            seen.append(str(error))
            raise

    with socket.socket() as held:
        # Bound but never listening: the port stays ours, and every connection is refused.
        held.bind(("127.0.0.1", 0))
        dsn = f"host=127.0.0.1 port={held.getsockname()[1]} dbname=none user=none connect_timeout=5"
        monkeypatch.setattr(watch, "hub_credentialed", lambda: True)
        monkeypatch.setattr(watch, "require_hub_dsn", lambda: dsn)
        monkeypatch.setattr(psycopg, "connect", recording)
        yield seen


@pytest.mark.parametrize("argv", [SESSION, STEER], ids=["session", "steer"])
def test_a_database_that_refuses_the_connection_is_exit_3(
    engine: _Engine, refusals: list[str], argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """The real driver is refused by the server: the same short error, exit 3, and nothing sent."""
    code, out, err = _run(capsys, argv)
    assert refusals, "the command never tried to reach the database"
    assert (code, out) == (3, "")
    assert len(err.splitlines()) <= 3
    assert "why:  the durable log store is unreachable" in err
    assert engine.sent == []


@pytest.mark.parametrize("argv", [SESSION, STEER], ids=["session", "steer"])
def test_a_caller_outside_the_task_scope_is_refused_with_exit_4(
    engine: _Engine, argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """You may not read it: an error on stderr with exit 4, never a line on stdout with exit 1."""
    _use_store(monkeypatch, [_started_in("p-other")])
    code, out, err = _run(capsys, argv)
    assert (code, out) == (4, "")
    assert err.startswith("error: you may not")
    assert engine.sent == []


@pytest.mark.usefixtures("engine")
def test_a_refused_caller_is_not_told_that_the_engine_keeps_no_transcript(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The refusal (exit 4) comes before the engine's own "cannot be read" (exit 3), and names no engine."""
    _use_store(monkeypatch, [_started_in("p-other", engine="codex")])
    code, out, err = _run(capsys, SESSION)
    assert (code, out) == (4, "")
    assert "codex" not in err
