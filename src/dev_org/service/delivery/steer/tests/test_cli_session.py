"""The ``session`` drill-in command: scoped, redacted, capability-aware.

The operator-insight drill-in (#155) must not print raw engine inputs, must
be scoped to the caller's identity and project, and must report honestly when
the engine that ran a task cannot serve a transcript. These tests exercise the
command's decision order: engine capability, identity/project scope, then
read-only render from the engine surface.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime

import pytest

from dev_org import cli
from dev_org.entries.cli.cli_shell import CliError, Exit
from dev_org.foundation.state.models import Event
from dev_org.foundation.support import issued_tokens
from dev_org.service.delivery import session_history_wiring, steer


@pytest.fixture(autouse=True)
def _operator_proven(monkeypatch: pytest.MonkeyPatch) -> None:
    """The operator ``roy`` holds an issued token, so the typed actor is proven (issue #271)."""
    monkeypatch.setenv(issued_tokens.OPERATOR_ENV, issued_tokens.issue("session", "ses-roy", actor_id="roy"))


def _args(**overrides: object) -> argparse.Namespace:
    base: dict[str, object] = {
        "task_id": "t-GH-170",
        "actor_id": "roy",
        "organization_id": "o-1",
        "project_id": "p-1",
        "role": "operator",
        # The session/steer commands take an optional prior-attempt selector
        # (issue #193); the CLI always supplies the attribute, so tests must
        # too.
        "attempt_id": "",
    }
    base.update(overrides)
    return argparse.Namespace(**base)  # type: ignore[arg-type]


def _start_event(*, engine: str, project_id: str) -> Event:
    return Event(
        id="ev-170",
        event_type="session.started",
        organization_id="o-1",
        project_id=project_id,
        task_id="t-GH-170",
        source=engine,
        occurred_at=datetime.now(UTC),
        recorded_at=datetime.now(UTC),
        payload={"engine_session_id": "ses_real"},
    )


def test_an_engine_without_a_transcript_reports_unavailable(monkeypatch, capsys) -> None:
    """A second engine with no transcript surface is offline, not empty."""
    monkeypatch.setattr(
        steer, "durable_task_events", lambda _task: [_start_event(engine="codex", project_id="p-1")]
    )

    with pytest.raises(CliError) as refusal:
        cli.session(_args())

    assert refusal.value.exit == Exit.UNREACHABLE
    assert "transcript cannot be read" in refusal.value.message
    assert "engine codex" in (refusal.value.why or "")
    assert capsys.readouterr().out == ""


def test_a_caller_outside_the_task_scope_is_denied(monkeypatch, capsys) -> None:
    """A caller whose project is outside the task's scope is refused."""
    monkeypatch.setattr(
        steer, "durable_task_events", lambda _task: [_start_event(engine="acp", project_id="p-1")]
    )

    with pytest.raises(CliError) as refusal:
        cli.session(_args(project_id="p-999"))

    assert refusal.value.exit == Exit.NOT_ALLOWED
    assert "may not read" in refusal.value.message
    assert capsys.readouterr().out == ""


def test_a_caller_with_no_identity_is_denied(monkeypatch, capsys) -> None:
    """Missing identity claims are refused by default, not guessed."""
    monkeypatch.setattr(
        steer, "durable_task_events", lambda _task: [_start_event(engine="acp", project_id="p-1")]
    )

    with pytest.raises(CliError) as refusal:
        cli.session(_args(actor_id="", project_id=""))

    assert refusal.value.exit == Exit.NOT_ALLOWED
    assert "you may not read the transcript" in refusal.value.message
    assert (refusal.value.why or "").startswith("identity check")
    assert capsys.readouterr().out == ""


def test_an_in_scope_caller_reads_the_redacted_transcript(monkeypatch, capsys) -> None:
    """A verified in-scope caller renders the transcript from the engine store."""
    monkeypatch.setattr(
        steer, "durable_task_events", lambda _task: [_start_event(engine="acp", project_id="p-1")]
    )

    class _Store:
        def session_exists(self, _session_id: str) -> bool:
            return True

        def session_title(self, _session_id: str) -> str | None:
            return "GH-170"

        def messages(self, _session_id: str) -> list[dict[str, object]]:
            return [{"id": "m1", "type": "user", "data": '{"text": "use token=sk-abcdef1234567890"}'}]

        def parts(self, _session_id: str) -> list[dict[str, object]]:
            return []

    monkeypatch.setattr(session_history_wiring, "opencode_session_store", _Store)

    code = cli.session(_args())

    text = capsys.readouterr().out
    assert code == 0
    assert "sk-abcdef1234567890" not in text
    assert "[REDACTED]" in text


def test_dev_org_session_reads_the_store_the_wiring_hands_it(monkeypatch, capsys) -> None:
    """The real ``dev-org session`` command line opens the store the wiring chooses (issue #4035)."""
    monkeypatch.setattr(
        steer, "durable_task_events", lambda _task: [_start_event(engine="acp", project_id="p-1")]
    )
    asked: list[str] = []

    class _Store:
        def session_exists(self, session_id: str) -> bool:
            asked.append(session_id)
            return True

        def session_title(self, _session_id: str) -> str | None:
            return "GH-170"

        def messages(self, _session_id: str) -> list[dict[str, object]]:
            return [{"id": "m1", "type": "user", "data": '{"text": "read through the wiring"}'}]

        def parts(self, _session_id: str) -> list[dict[str, object]]:
            return []

    monkeypatch.setattr(session_history_wiring, "opencode_session_store", _Store)
    argv = ["session", "--task", "t-GH-170", "--actor", "roy", "--project", "p-1", "--org", "o-1"]

    code = cli.main([*argv, "--role", "operator"])

    assert code == 0
    assert "ses_real" in asked
    assert "read through the wiring" in capsys.readouterr().out


def test_no_recorded_session_says_so_honestly(monkeypatch, capsys) -> None:
    """A task with no recorded session reports that, regardless of identity."""
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: [])

    code = cli.session(_args())

    assert code == 0
    assert "no engine session recorded" in capsys.readouterr().out


_ARGV = ["session", "--task", "t-GH-170", "--actor", "roy", "--org", "o-1", "--role", "operator"]


def test_dev_org_session_with_a_read_log_and_no_session_prints_one_line(monkeypatch, capsys) -> None:
    """A log that was read and holds no session is one stdout line and exit 0 (CLI-R8, issue #5473)."""
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: [])

    code = cli.main([*_ARGV, "--project", "p-1"])

    out = capsys.readouterr().out
    assert code == Exit.OK
    assert out.strip().splitlines() == ["no engine session recorded for task t-GH-170."]


def test_dev_org_session_with_an_unreadable_log_exits_3_naming_the_log(monkeypatch, capsys) -> None:
    """A log that cannot be read is an error naming it and exit 3, never "nothing" (issue #5473)."""
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: None)

    code = cli.main([*_ARGV, "--project", "p-1"])

    captured = capsys.readouterr()
    assert code == Exit.UNREACHABLE
    assert "no engine session recorded" not in captured.out + captured.err
    why = [line.split(maxsplit=1)[1] for line in captured.err.splitlines() if line.strip().startswith("why:")]
    assert why == ["the durable log store is unreachable"]


def test_dev_org_session_for_a_caller_outside_the_scope_exits_4(monkeypatch, capsys) -> None:
    """A caller who may not read the session gets an error and exit 4, nothing on stdout (issue #5473)."""
    monkeypatch.setattr(
        steer, "durable_task_events", lambda _task: [_start_event(engine="acp", project_id="p-1")]
    )

    code = cli.main([*_ARGV, "--project", "p-999"])

    captured = capsys.readouterr()
    assert code == Exit.NOT_ALLOWED
    assert captured.out == ""
    assert "may not read" in captured.err


def test_a_typed_actor_without_an_issued_identity_is_not_allowed(monkeypatch, capsys) -> None:
    """A typed --actor with no issued token, or another actor's token, is refused (issue #271)."""
    monkeypatch.setattr(
        steer, "durable_task_events", lambda _task: [_start_event(engine="acp", project_id="p-1")]
    )
    monkeypatch.delenv(issued_tokens.OPERATOR_ENV)
    with pytest.raises(CliError) as refusal:
        cli.session(_args())
    assert refusal.value.exit == Exit.NOT_ALLOWED
    assert "not verified" in refusal.value.why

    monkeypatch.setenv(issued_tokens.OPERATOR_ENV, issued_tokens.issue("session", "ses-eve", actor_id="eve"))
    with pytest.raises(CliError) as refusal:
        cli.session(_args())
    assert refusal.value.exit == Exit.NOT_ALLOWED
    assert capsys.readouterr().out == ""
