"""Steer tells a session store it cannot read from a store with no session (issue #5483).

The fakes stand in for the durable log's own store, one level below the
lookup ``steer`` calls, so the whole read path of the command runs: a store
whose read fails must give exit 3 with nothing sent (CLI-R8), and a store that
answers without a session for the task keeps its line and exit 0. No real
engine or provider is reached; the engine is a double that records each send.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org import cli, issued_tokens, steer
from dev_org.agents.protocol import ATTEMPT_ENV
from dev_org.follow import watch

if TYPE_CHECKING:
    from dev_org.state.models import Event

TASK = "t-GH-5483"
ARGV = ["steer", "--task", TASK, "--text", "hello", "--actor", "roy", "--org", "o-1", "--project", "p-1"]


class _Connection:
    """A connection double that only remembers it was closed."""

    closed = False

    def close(self) -> None:
        self.closed = True


class _UnreadableStore:
    """A durable store whose every read fails, as a broken database would."""

    def all_events(self) -> list[Event]:
        refused = "the database refused the read"
        raise OSError(refused)


class _EmptyStore:
    """A durable store that answers, and holds no event for any task."""

    def all_events(self) -> list[Event]:
        return []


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
    monkeypatch.setattr("dev_org.commands.privilege.gate_privileged", lambda _command: None)
    monkeypatch.setattr(steer, "SessionSteer", lambda: double)
    return double


def _use_store(monkeypatch: pytest.MonkeyPatch, store: object) -> _Connection:
    """Open the given fake store wherever the durable log is read, and hand back its connection."""
    connection = _Connection()
    monkeypatch.setattr(watch, "_open_event_log", lambda: (connection, store))
    return connection


def _run(capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    capsys.readouterr()
    code = cli.main(ARGV)
    shown = capsys.readouterr()
    return code, shown.out, shown.err


def test_an_unreadable_store_exits_3_naming_the_log_and_sends_nothing(
    engine: _Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A store whose read fails is exit 3, its ``why:`` names the durable log, and no text is sent."""
    connection = _use_store(monkeypatch, _UnreadableStore())
    code, out, err = _run(capsys)
    assert (code, out) == (3, "")
    assert "why:  the durable log store is unreachable" in err
    assert engine.sent == []
    assert connection.closed


def test_a_store_without_a_session_keeps_its_line_and_exit_0(
    engine: _Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A store that answers with no session for the task prints the present line and exits 0."""
    _use_store(monkeypatch, _EmptyStore())
    assert _run(capsys) == (0, f"no engine session recorded for task {TASK}.\n", "")
    assert engine.sent == []
