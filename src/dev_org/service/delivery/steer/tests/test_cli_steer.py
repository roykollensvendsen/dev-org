"""The ``steer`` command is gated so a read-only operator cannot steer (t-GH-194).

Every steer into a running delivery session is a write to a live engine
session, so it must be refused for a read-only operator and for a client
without the task's project scope, before any engine session write. An
authorized operator's steer must leave admission (the server's receipt) and
consumption evidence in the durable log, attributed to the operator and the
session, and an unreachable session must surface a diagnostic rather than a
false admission (section 8.9, A83).

These tests exercise the command's decision order: no recorded session, then
verified identity and project scope, then the read-only role gate, then the
engine delivery, then the evidence.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime

import pytest

from dev_org import cli
from dev_org.adapters.agents.session_steer import SteerError
from dev_org.entries.cli.cli_shell import CliError, Exit
from dev_org.foundation.state.models import Event
from dev_org.foundation.support import issued_tokens
from dev_org.service.delivery import steer


@pytest.fixture(autouse=True)
def _operator_proven(monkeypatch: pytest.MonkeyPatch) -> None:
    """The operator ``roy`` holds an issued token, so the typed actor is proven (issue #271)."""
    monkeypatch.setenv(issued_tokens.OPERATOR_ENV, issued_tokens.issue("session", "ses-roy", actor_id="roy"))


def _args(**overrides: object) -> argparse.Namespace:
    base: dict[str, object] = {
        "task_id": "t-GH-194",
        "text": "Please check the failing test.",
        "actor_id": "roy",
        "organization_id": "o-1",
        "project_id": "p-1",
        "role": "operator",
        "attempt_id": "",
    }
    base.update(overrides)
    return argparse.Namespace(**base)  # type: ignore[arg-type]


def _start_event(*, project_id: str, attempt_id: str = "") -> Event:
    return Event(
        id="ev-194",
        event_type="session.started",
        organization_id="o-1",
        project_id=project_id,
        task_id="t-GH-194",
        attempt_id=attempt_id or None,
        source="acp",
        occurred_at=datetime.now(UTC),
        recorded_at=datetime.now(UTC),
        payload={"engine_session_id": "ses_194"},
    )


class _DeliveringSteer:
    """A steer adapter double that records every call and answers a receipt."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def steer(self, *, session_id: str, text: str) -> str:
        self.calls.append((session_id, text))
        return "msg_delivered"


def test_a_read_only_operator_is_refused_before_any_engine_write(monkeypatch, capsys) -> None:
    """An observer role is denied without ever calling the engine adapter."""
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: [_start_event(project_id="p-1")])
    delivering = _DeliveringSteer()
    monkeypatch.setattr(steer, "SessionSteer", lambda: delivering)
    evidence: list[Event] = []
    monkeypatch.setattr(steer, "_append_steer_event", evidence.append)

    with pytest.raises(CliError) as refusal:
        cli.steer(_args(role="observer"))

    assert refusal.value.exit == Exit.NOT_ALLOWED
    assert "read-only" in (refusal.value.why or "")
    assert capsys.readouterr().out == ""
    assert delivering.calls == []  # no engine session write happened
    assert evidence == []  # a refused steer leaves no admission evidence


def test_an_unknown_role_is_refused(monkeypatch) -> None:
    """An unrecognized role falls back to read access and cannot steer."""
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: [_start_event(project_id="p-1")])
    delivering = _DeliveringSteer()
    monkeypatch.setattr(steer, "SessionSteer", lambda: delivering)

    with pytest.raises(CliError) as refusal:
        cli.steer(_args(role="mystery-role"))

    assert refusal.value.exit == Exit.NOT_ALLOWED
    assert delivering.calls == []


def test_a_caller_outside_the_task_scope_is_refused(monkeypatch) -> None:
    """A project-scoped caller outside the task's own scope is denied."""
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: [_start_event(project_id="p-1")])
    delivering = _DeliveringSteer()
    monkeypatch.setattr(steer, "SessionSteer", lambda: delivering)

    with pytest.raises(CliError) as refusal:
        cli.steer(_args(project_id="p-999"))

    assert refusal.value.exit == Exit.NOT_ALLOWED
    assert "outside the project scope" in (refusal.value.why or "")
    assert delivering.calls == []


def test_a_caller_with_no_identity_is_refused(monkeypatch) -> None:
    """Missing identity claims are denied by default, not guessed."""
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: [_start_event(project_id="p-1")])
    delivering = _DeliveringSteer()
    monkeypatch.setattr(steer, "SessionSteer", lambda: delivering)

    with pytest.raises(CliError) as refusal:
        cli.steer(_args(actor_id="", project_id=""))

    assert refusal.value.exit == Exit.NOT_ALLOWED
    assert "you may not use steer" in refusal.value.message
    assert delivering.calls == []


def test_an_authorized_operator_is_accepted_with_admission_and_consumption_evidence(
    monkeypatch, capsys
) -> None:
    """An in-scope operator's steer delivers and leaves both evidence events."""
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: [_start_event(project_id="p-1")])
    delivering = _DeliveringSteer()
    monkeypatch.setattr(steer, "SessionSteer", lambda: delivering)
    evidence: list[Event] = []
    monkeypatch.setattr(steer, "_append_steer_event", evidence.append)

    code = cli.steer(_args())

    out = capsys.readouterr().out
    assert code == 0
    assert "delivered to ses_194 (message msg_delivered)" in out
    assert delivering.calls == [("ses_194", "Please check the failing test.")]
    # admission (server receipt) and a distinct consumption event both recorded
    assert [event.event_type for event in evidence] == ["steer.admitted", "steer.consumed"]
    for event in evidence:
        assert event.task_id == "t-GH-194"
        assert event.organization_id == "o-1"
        assert event.project_id == "p-1"
        assert event.payload["actor_id"] == "roy"
        assert event.payload["message_id"] == "msg_delivered"
        assert event.payload["session_id"] == "ses_194"


def test_an_unreachable_session_surfaces_a_diagnostic_not_a_false_admission(monkeypatch) -> None:
    """A connection failure is named; no admission receipt is claimed."""
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: [_start_event(project_id="p-1")])

    class _Down:
        def steer(self, *, session_id: str, text: str) -> str:
            del session_id, text
            reason = "steer could not reach the engine server: connection refused"
            raise SteerError(reason)

    monkeypatch.setattr(steer, "SessionSteer", _Down)
    evidence: list[Event] = []
    monkeypatch.setattr(steer, "_append_steer_event", evidence.append)

    with pytest.raises(CliError) as refusal:
        cli.steer(_args())

    assert refusal.value.exit == Exit.UNREACHABLE
    assert "could not reach" in (refusal.value.why or "")
    assert evidence == []  # never a false admission


def test_no_recorded_session_is_refused_before_any_gate(monkeypatch, capsys) -> None:
    """A task with no recorded session is refused with exit 1 and a next step, before any gate."""
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: [])

    with pytest.raises(CliError) as refusal:
        cli.steer(_args())

    assert refusal.value.exit == Exit.FAILED
    assert refusal.value.message == "no engine session is recorded for task t-GH-194"
    assert refusal.value.next == "dev-org status"
    assert capsys.readouterr().out == ""
