"""The ``say`` command reaches a running session and proves receipt (DEL-R44).

``dev-org say <issue> "<words>"`` is the operator's way to speak into a
running delivery: the words travel through the engine's own steering channel
— never a second prompt — and once the engine has taken them in, dev-org
writes ``said`` (``operator.said`` with the text and the session), which
proves receipt, not action. An engine session carrying the attempt mark is
refused (DEL-R23), a dry run sends nothing, and a task with no recorded
session says so honestly.

These tests exercise the command's decision order: attempt mark, issue and
words, hub mandate, recorded session, dry run, then identity, scope, role,
the engine delivery, and the evidence.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime

import pytest

from dev_org import cli
from dev_org.agents.session_steer import SteerError
from dev_org.cli_shell import CliError, Exit
from dev_org.core.attempt_mark import ATTEMPT_ENV
from dev_org.state.models import Event


def _args(**overrides: object) -> argparse.Namespace:
    base: dict[str, object] = {
        "issue": "194",
        "words": "Keep the currency symbol in front of the amount.",
        "actor_id": "roy",
        "organization_id": "o-1",
        "project_id": "p-1",
        "role": "operator",
        "attempt_id": "",
        "dry_run": False,
    }
    base.update(overrides)
    return argparse.Namespace(**base)  # type: ignore[arg-type]


def _start_event(*, project_id: str) -> Event:
    return Event(
        id="ev-say-1",
        event_type="session.started",
        organization_id="o-1",
        project_id=project_id,
        task_id="t-GH-194",
        attempt_id=None,
        source="acp",
        occurred_at=datetime.now(UTC),
        recorded_at=datetime.now(UTC),
        payload={"engine_session_id": "ses_say"},
    )


class _DeliveringSteer:
    """A steer adapter double that records every call and answers a receipt."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def steer(self, *, session_id: str, text: str) -> str:
        self.calls.append((session_id, text))
        return "msg_said"


def test_an_engine_session_is_refused_with_exit_four(monkeypatch) -> None:
    """DEL-R23: an engine carrying the attempt mark may not say (exit 4).

    The words would count as the operator's, so the command is refused before
    any session write, with the mark named in the reason.
    """
    monkeypatch.setenv(ATTEMPT_ENV, "GH-194.3")
    delivering = _DeliveringSteer()
    monkeypatch.setattr(cli, "SessionSteer", lambda: delivering)
    evidence: list[Event] = []
    monkeypatch.setattr(cli, "_append_steer_event", evidence.append)

    code = cli.say(_args())

    assert code == 4
    assert delivering.calls == []
    assert evidence == []


def test_no_recorded_session_says_so_honestly(monkeypatch, capsys) -> None:
    """A task with no recorded session reports that, before any gate."""
    monkeypatch.setattr(cli, "_durable_events", lambda: None)

    code = cli.say(_args())

    assert code == Exit.OK
    assert "no engine session recorded for task t-GH-194." in capsys.readouterr().out


def test_a_dry_run_names_the_words_and_sends_nothing(monkeypatch, capsys) -> None:
    """The dry run shows the target and the words; no engine write happens."""
    monkeypatch.setattr(cli, "_durable_events", lambda: [_start_event(project_id="p-1")])
    delivering = _DeliveringSteer()
    monkeypatch.setattr(cli, "SessionSteer", lambda: delivering)
    evidence: list[Event] = []
    monkeypatch.setattr(cli, "_append_steer_event", evidence.append)

    code = cli.say(_args(dry_run=True))

    assert code == Exit.OK
    out = capsys.readouterr().out
    assert "would say to #194 (session ses_say)" in out
    assert "Keep the currency symbol" in out
    assert delivering.calls == []
    assert evidence == []


def test_an_authorized_operator_says_and_the_engine_takes_it_in(monkeypatch, capsys) -> None:
    """DEL-R44: the words reach the session and ``said`` proves receipt.

    The delivery goes through the engine's own steering channel, and the
    durable log carries the steer admission and consumption plus the
    ``operator.said`` record with the text and the session it reached.
    """
    monkeypatch.setattr(cli, "_durable_events", lambda: [_start_event(project_id="p-1")])
    delivering = _DeliveringSteer()
    monkeypatch.setattr(cli, "SessionSteer", lambda: delivering)
    evidence: list[Event] = []
    monkeypatch.setattr(cli, "_append_steer_event", evidence.append)

    code = cli.say(_args())

    assert code == Exit.OK
    assert "said to #194 (message msg_said)" in capsys.readouterr().out
    # The words travelled through the engine's own steering channel.
    assert delivering.calls == [("ses_say", "Keep the currency symbol in front of the amount.")]
    types = [event.event_type for event in evidence]
    assert types == ["steer.admitted", "steer.consumed", "operator.said"]
    said = evidence[-1]
    assert said.payload["text"] == "Keep the currency symbol in front of the amount."
    assert said.payload["session"] == "ses_say"
    assert said.task_id == "t-GH-194"


def test_a_read_only_operator_is_refused_before_any_engine_write(monkeypatch) -> None:
    """An observer role is denied without ever calling the engine adapter."""
    monkeypatch.setattr(cli, "_durable_events", lambda: [_start_event(project_id="p-1")])
    delivering = _DeliveringSteer()
    monkeypatch.setattr(cli, "SessionSteer", lambda: delivering)

    with pytest.raises(CliError) as refusal:
        cli.say(_args(role="observer"))

    assert refusal.value.exit == Exit.NOT_ALLOWED
    assert "read-only" in (refusal.value.why or "")
    assert delivering.calls == []


def test_an_unreachable_session_surfaces_a_diagnostic_not_a_false_receipt(monkeypatch) -> None:
    """A connection failure is named; no receipt is claimed for words not taken."""
    monkeypatch.setattr(cli, "_durable_events", lambda: [_start_event(project_id="p-1")])

    class _Down:
        def steer(self, *, session_id: str, text: str) -> str:
            del session_id, text
            reason = "steer could not reach the engine server: connection refused"
            raise SteerError(reason)

    monkeypatch.setattr(cli, "SessionSteer", _Down)
    evidence: list[Event] = []
    monkeypatch.setattr(cli, "_append_steer_event", evidence.append)

    with pytest.raises(CliError) as refusal:
        cli.say(_args())

    assert refusal.value.exit == Exit.UNREACHABLE
    assert evidence == []


@pytest.mark.parametrize("issue", ["GH-194", "t-GH-194", "#194"])
def test_the_issue_may_be_written_the_way_the_operator_reads_it(monkeypatch, capsys, issue: str) -> None:
    """A bare number, a GitHub id, or the task id all name the same task."""
    monkeypatch.setattr(cli, "_durable_events", lambda: None)

    code = cli.say(_args(issue=issue))

    assert code == Exit.OK
    assert "no engine session recorded for task t-GH-194." in capsys.readouterr().out


def test_words_that_are_not_an_issue_are_a_usage_error() -> None:
    """A word that names no issue is refused as usage, never guessed."""
    with pytest.raises(CliError) as refusal:
        cli.say(_args(issue="the delivery"))

    assert refusal.value.exit == Exit.USAGE


def test_say_needs_words() -> None:
    """Empty words are a usage error: there is nothing to say."""
    with pytest.raises(CliError) as refusal:
        cli.say(_args(words="   "))

    assert refusal.value.exit == Exit.USAGE
