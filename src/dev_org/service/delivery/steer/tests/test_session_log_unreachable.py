"""An unreadable log is "could not be read", never "no session" (issue #5498).

``dev-org session --task`` and ``dev-org steer`` both look up the task's engine
session in the durable log. When that log cannot be reached they must say so
and exit 3 (CLI-R8), and steer must send nothing; a readable log without a
session for the task is still "nothing recorded" with exit 0 for ``session``,
and a refusal with exit 1 for ``steer`` (CLI-R28, issue #5840).
"""

from __future__ import annotations

import pytest

from dev_org import cli
from dev_org.adapters.agents.protocol import ATTEMPT_ENV
from dev_org.foundation.support import issued_tokens
from dev_org.service.delivery import steer

TASK = "t-GH-5498"
UNREADABLE = (
    "error: the log cannot be read\n  why:  the durable log store is unreachable\n  next: dev-org doctor\n"
)
IDENTITY = ["--actor", "roy", "--org", "o-1", "--project", "p-1"]


class _Engine:
    """An engine session that records every text sent into it."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    def steer(self, *, session_id: str, text: str) -> str:
        self.sent.append(f"{session_id}:{text}")
        return "msg-1"


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> _Engine:
    """A proven operator ``roy`` on the hub, with an engine that records what reaches it."""
    double = _Engine()
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    monkeypatch.setenv(issued_tokens.OPERATOR_ENV, issued_tokens.issue("session", "ses-roy", actor_id="roy"))
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _command: None)
    monkeypatch.setattr(steer, "SessionSteer", lambda: double)
    return double


def _run(capsys: pytest.CaptureFixture[str], argv: list[str]) -> tuple[int, str, str]:
    capsys.readouterr()
    code = cli.main(argv)
    shown = capsys.readouterr()
    return code, shown.out, shown.err


@pytest.mark.usefixtures("engine")
def test_session_says_the_log_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With the log unreachable, ``session --task`` names the log in ``why:`` and exits 3."""
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: None)
    assert _run(capsys, ["session", "--task", TASK, *IDENTITY]) == (3, "", UNREADABLE)


def test_steer_says_the_log_cannot_be_read_and_sends_nothing(
    engine: _Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With the log unreachable, ``steer`` exits 3 and no text reaches any engine session."""
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: None)
    assert _run(capsys, ["steer", "--task", TASK, "--text", "hello", *IDENTITY]) == (3, "", UNREADABLE)
    assert engine.sent == []


def test_a_readable_log_without_a_session_is_still_nothing(
    engine: _Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A readable log with no session is "nothing recorded" for ``session`` and exit 1 for ``steer``."""
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: [])
    none = f"no engine session recorded for task {TASK}.\n"
    assert _run(capsys, ["session", "--task", TASK, *IDENTITY]) == (0, none, "")
    code, out, err = _run(capsys, ["steer", "--task", TASK, "--text", "hello", *IDENTITY])
    assert (code, out) == (1, "")
    assert err.startswith(f"error: no engine session is recorded for task {TASK}\n")
    assert engine.sent == []
