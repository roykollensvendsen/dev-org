"""Recording who steered a session asks only to add an event (issue #3072).

Each test store below offers ``append_event`` and nothing else, so steering
code that reached for another kind of record would fail.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol, get_args, get_protocol_members, get_type_hints, is_protocol

import pytest

from dev_org import cli
from dev_org.foundation.state.models import Event
from dev_org.foundation.state.pg.pg_store import PostgresStore
from dev_org.foundation.support import issued_tokens
from dev_org.model.contracts.adapter_contracts.engine import ATTEMPT_ENV
from dev_org.service.delivery import steer

TASK = "t-GH-3072"


class OnlyAddsEvents:
    """A log that can be added to, with no other operation."""

    def __init__(self) -> None:
        self.events: list[Event] = []

    def append_event(self, event: Event) -> None:
        self.events.append(event)


class RefusesEvents:
    """A log that fails on every write, and counts the tries."""

    def __init__(self) -> None:
        self.tries = 0

    def append_event(self, event: Event) -> None:
        self.tries += 1
        message = f"no database for {event.id}"
        raise ConnectionError(message)


class Engine:
    """An engine that takes every message."""

    def steer(self, *, session_id: str, text: str) -> str:
        return f"msg-{session_id}-{len(text)}"


class AlsoReads(Protocol):
    """A contract that offers one operation too many."""

    def append_event(self, event: Event) -> None: ...

    def all_events(self) -> list[Event]: ...


def _only_adds_events(returned: object) -> bool:
    """Whether a return type is, besides None, only a contract for adding events."""
    offered = [kind for kind in get_args(returned) or (returned,) if kind is not type(None)]
    return bool(offered) and all(
        is_protocol(kind) and get_protocol_members(kind) == {"append_event"} for kind in offered
    )


def test_steering_may_only_add_events() -> None:
    """Steering gets a contract with one operation; a concrete or wider store is refused."""
    assert _only_adds_events(get_type_hints(vars(steer)["_evidence_store"])["return"])
    assert not _only_adds_events(PostgresStore | None)
    assert not _only_adds_events(AlsoReads | None)


@pytest.fixture
def _steerable(monkeypatch: pytest.MonkeyPatch) -> None:
    """One task with a running session, and the proven operator ``roy``."""
    now = datetime.now(UTC)
    started = Event(
        id="ev-1",
        event_type="session.started",
        organization_id="o-1",
        project_id="p-1",
        task_id=TASK,
        attempt_id="a-1",
        source="acp",
        occurred_at=now,
        recorded_at=now,
        payload={"engine_session_id": "ses-1"},
    )
    token = issued_tokens.issue("session", "ses-roy", actor_id="roy")
    # The operator types this command; a delivery's own checks run inside a marked engine session.
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    monkeypatch.setenv(issued_tokens.OPERATOR_ENV, token)
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _verb: None)
    monkeypatch.setattr(steer, "SessionSteer", Engine)
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: [started])


def _steer_with(log: steer.SteerEvents, monkeypatch: pytest.MonkeyPatch) -> int:
    """The exit code of one real ``dev-org steer`` call that records to ``log``."""
    monkeypatch.setattr(steer, "_evidence_store", lambda: log)
    who = ["--actor", "roy", "--org", "o-1", "--project", "p-1"]
    return cli.main(["steer", "--task", TASK, "--text", "hello", *who])


@pytest.mark.usefixtures("_steerable")
def test_a_steer_event_is_saved_through_the_narrow_contract(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command records who steered; a log that fails changes nothing for the caller."""
    log = OnlyAddsEvents()
    assert _steer_with(log, monkeypatch) == 0
    delivered = capsys.readouterr().out
    assert "delivered to ses-1" in delivered
    assert [event.event_type for event in log.events] == ["steer.admitted", "steer.consumed"]
    assert {(event.task_id, event.payload["actor_id"]) for event in log.events} == {(TASK, "roy")}

    broken = RefusesEvents()
    assert _steer_with(broken, monkeypatch) == 0
    assert capsys.readouterr().out == delivered
    assert broken.tries == 2
