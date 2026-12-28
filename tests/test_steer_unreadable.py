"""The steer command tells an unreadable session store from one with no session (issue #5483, CLI-R8).

Both answers are driven by a fake durable log: ``None`` is a store that
cannot be read, an empty list is a store that answered and holds nothing.
A fake engine adapter records every call, so no real engine is reached.
"""

from __future__ import annotations

import argparse

import pytest

from dev_org import cli, issued_tokens, steer
from dev_org.cli_shell import CliError, Exit


@pytest.fixture(autouse=True)
def _operator_proven(monkeypatch: pytest.MonkeyPatch) -> None:
    """The operator ``roy`` holds an issued token, so the typed actor is proven."""
    monkeypatch.setenv(issued_tokens.OPERATOR_ENV, issued_tokens.issue("session", "ses-roy", actor_id="roy"))


class _RecordingSteer:
    """An engine adapter double that records every call it is asked to send."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def steer(self, *, session_id: str, text: str) -> str:
        self.calls.append((session_id, text))
        return "msg_never"


_ARGV = ["steer", "--task", "t-GH-5483", "--text", "hello"]
_ARGV += ["--actor", "roy", "--org", "o-1", "--project", "p-1"]


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """The calls the fake engine received; the real engine is never built."""
    engine = _RecordingSteer()
    monkeypatch.setattr(steer, "SessionSteer", lambda: engine)
    return engine.calls


def test_steer_with_an_unreadable_store_exits_3_naming_the_log(monkeypatch, capsys, sent) -> None:
    """A store that cannot be read is exit 3 with a why naming it, and nothing is sent."""
    monkeypatch.setattr(steer, "durable_events", lambda: None)

    code = cli.main(_ARGV)

    captured = capsys.readouterr()
    assert code == Exit.UNREACHABLE
    assert "no engine session recorded" not in captured.out + captured.err
    why = [line.split(maxsplit=1)[1] for line in captured.err.splitlines() if line.strip().startswith("why:")]
    assert why == ["the durable log store is unreachable"]
    assert sent == []


def test_steer_with_a_read_store_and_no_session_keeps_its_line(monkeypatch, capsys, sent) -> None:
    """A store that answered with no session keeps the one stdout line and exit 0."""
    monkeypatch.setattr(steer, "durable_events", list)

    code = cli.main(_ARGV)

    assert code == Exit.OK
    assert capsys.readouterr().out.strip().splitlines() == ["no engine session recorded for task t-GH-5483."]
    assert sent == []


def test_steer_direct_call_with_an_unreadable_store_sends_nothing(monkeypatch, sent) -> None:
    """Called directly, the command raises the unreadable-log error before any engine write."""
    monkeypatch.setattr(steer, "durable_events", lambda: None)
    args = argparse.Namespace(
        task_id="t-GH-5483",
        text="hello",
        actor_id="roy",
        organization_id="o-1",
        project_id="p-1",
        role="operator",
        attempt_id="",
    )

    with pytest.raises(CliError) as refusal:
        cli.steer(args)

    assert refusal.value.exit == Exit.UNREACHABLE
    assert sent == []
