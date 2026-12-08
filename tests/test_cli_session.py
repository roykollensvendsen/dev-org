"""The ``session`` drill-in command: scoped, redacted, capability-aware.

The operator-insight drill-in (#155) must not print raw engine inputs, must
be scoped to the caller's identity and project, and must report honestly when
the engine that ran a task cannot serve a transcript. These tests exercise the
command's decision order: engine capability, identity/project scope, then
read-only render from the engine surface.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime

import pytest

from dev_org import cli
from dev_org.cli_shell import CliError, Exit
from dev_org.commands import show as _show_cmd
from dev_org.state.models import Event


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
    monkeypatch.setattr(cli, "_durable_events", lambda: [_start_event(engine="codex", project_id="p-1")])

    with pytest.raises(CliError) as refusal:
        cli.session(_args())

    assert refusal.value.exit == Exit.UNREACHABLE
    assert "transcript cannot be read" in refusal.value.message
    assert "engine codex" in (refusal.value.why or "")
    assert capsys.readouterr().out == ""


def test_a_caller_outside_the_task_scope_is_denied(monkeypatch, capsys) -> None:
    """A caller whose project is outside the task's scope is refused."""
    monkeypatch.setattr(cli, "_durable_events", lambda: [_start_event(engine="acp", project_id="p-1")])

    with pytest.raises(CliError) as refusal:
        cli.session(_args(project_id="p-999"))

    assert refusal.value.exit == Exit.NOT_ALLOWED
    assert "may not read" in refusal.value.message
    assert capsys.readouterr().out == ""


def test_a_caller_with_no_identity_is_denied(monkeypatch, capsys) -> None:
    """Missing identity claims are refused by default, not guessed."""
    monkeypatch.setattr(cli, "_durable_events", lambda: [_start_event(engine="acp", project_id="p-1")])

    with pytest.raises(CliError) as refusal:
        cli.session(_args(actor_id="", project_id=""))

    assert refusal.value.exit == Exit.NOT_ALLOWED
    assert "you may not use session" in refusal.value.message
    assert capsys.readouterr().out == ""


def test_an_in_scope_caller_reads_the_redacted_transcript(monkeypatch, capsys) -> None:
    """A verified in-scope caller renders the transcript from the engine store."""
    monkeypatch.setattr(cli, "_durable_events", lambda: [_start_event(engine="acp", project_id="p-1")])

    class _Store:
        def session_exists(self, _session_id: str) -> bool:
            return True

        def session_title(self, _session_id: str) -> str | None:
            return "GH-170"

        def messages(self, _session_id: str) -> list[dict[str, object]]:
            return [{"id": "m1", "type": "user", "data": '{"text": "use token=sk-abcdef1234567890"}'}]

        def parts(self, _session_id: str) -> list[dict[str, object]]:
            return []

    monkeypatch.setattr(cli, "opencode_session_store", _Store)

    code = cli.session(_args())

    text = capsys.readouterr().out
    assert code == 0
    assert "sk-abcdef1234567890" not in text
    assert "[REDACTED]" in text


def test_no_recorded_session_says_so_honestly(monkeypatch, capsys) -> None:
    """A task with no recorded session reports that, regardless of identity."""
    monkeypatch.setattr(cli, "_durable_events", lambda: None)

    code = cli.session(_args())

    assert code == 0
    assert "no engine session recorded" in capsys.readouterr().out


# -- `show --json` carries the issue's delivery pull request (GIT-R26) --------


def _show_args(**overrides: object) -> argparse.Namespace:
    """The namespace the ``show`` command reads."""
    base: dict[str, object] = {
        "issue": "77",
        "repo": "roykollensvendsen/dev-org",
        "json": False,
    }
    base.update(overrides)
    return argparse.Namespace(**base)  # type: ignore[arg-type]


class _FakePullRequestSource:
    """A pull-request reader double for the show command."""

    def __init__(self, *, pr: dict[str, object] | None) -> None:
        """Record the pull request mapping to answer with, or none."""
        self.pr = pr

    def pull_request_v1(self, external_id: str) -> dict[str, object] | None:
        del external_id
        return self.pr


def test_show_json_carries_the_pull_request_object(monkeypatch, capsys) -> None:
    """``dev-org show 77 --json`` carries the dev-org.pull-request.v1 object.

    The pull request names the delivery's branch, author, state and merge,
    so a reader sees who opened the PR and where it stands without guessing.
    """
    monkeypatch.setattr(
        _show_cmd,
        "_row",
        lambda _repo, number: {"external_id": number, "title": "Rows", "state": "open"},
    )
    monkeypatch.setattr(
        _show_cmd,
        "_pull_request_source",
        lambda _repo: _FakePullRequestSource(
            pr={
                "schema": "dev-org.pull-request.v1",
                "number": 101,
                "title": "Rows",
                "branch": "devorg-t-GH-77-fix",
                "author": "worker-1",
                "state": "open",
                "draft": True,
                "head_sha": "abc123",
                "merged_at": None,
                "merged_by": None,
            }
        ),
    )

    code = cli.show(_show_args(json=True))

    assert code == 0
    obj = json.loads(capsys.readouterr().out)
    pull_request: dict[str, object] = obj["pull_request"]
    assert pull_request["schema"] == "dev-org.pull-request.v1"
    assert pull_request["branch"] == "devorg-t-GH-77-fix"
    assert pull_request["author"] == "worker-1"
    assert pull_request["state"] == "open"
    assert pull_request["merged_at"] is None


def test_show_json_reports_a_missing_pull_request_as_null_not_guessed(monkeypatch, capsys) -> None:
    """An issue with no delivery PR yields a stable null-shaped object.

    Every field reads null and ``exists`` is False, so a reader never has to
    guess whether a missing key meant no PR, no value, or an unreadable
    board (GIT-R26: a fact that cannot be known is null).
    """
    monkeypatch.setattr(
        _show_cmd,
        "_row",
        lambda _repo, number: {"external_id": number, "title": "Rows", "state": "open"},
    )
    monkeypatch.setattr(
        _show_cmd,
        "_pull_request_source",
        lambda _repo: _FakePullRequestSource(pr=None),
    )

    code = cli.show(_show_args(json=True))

    assert code == 0
    pull_request = json.loads(capsys.readouterr().out)["pull_request"]
    assert pull_request["exists"] is False
    assert pull_request["schema"] == "dev-org.pull-request.v1"
    assert pull_request["number"] is None
    assert pull_request["state"] is None


def test_show_with_no_issue_says_so_and_exits_one(monkeypatch) -> None:
    """A number with no issue is a concrete miss, code 1 (GIT-R26)."""
    monkeypatch.setattr(_show_cmd, "_row", lambda _repo, _number: None)

    with pytest.raises(CliError) as miss:
        cli.show(_show_args(json=False))
    assert miss.value.exit == Exit.FAILED
    assert "does not exist" in miss.value.message
