"""Each attempt hands its engine exactly one brief, as its first message (DEL-R40).

A retry that sent a second brief, or a session that began with none, would
give the engine two stories or none. These tests run real attempts through
the delivery runner and the ACP adapter, whose engine is a scripted
connection that keeps every message it was sent, and count the briefs.

The brief is the message that starts with ``Start task``; anything else a
session receives later (a reason to carry on, a reminder for the report)
answers the turn and never retells the issue.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
from dataclasses import dataclass, field

import pytest

from dev_org.adapters.agents.acp import AcpAdapter, subjects
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import FakeBoard, FakeGateway, FakeGit

BRIEF_START = "Start task "
FIRST_BODY = "The cart shows 49.5 where the product page shows 49.50."
SECOND_BODY = "Every price has two decimals; a whole amount shows 49.00."


@dataclass
class Session:
    """One engine session and every message it was sent, in order."""

    session_id: str
    messages: list[str] = field(default_factory=list)


class ScriptedConnection:
    """An ACP connection that commits a change and a report on its first message."""

    def __init__(self, sessions: list[Session]) -> None:
        """Keep every session opened on this connection in ``sessions``."""
        self.sessions = sessions

    async def new_session(self, *, cwd: str, config_options: list[object] | None = None) -> object:
        """Open a new session in ``cwd``; its id counts the sessions so far."""
        del config_options
        self.cwd = pathlib.Path(cwd)
        self.sessions.append(Session(f"sid-{len(self.sessions) + 1}"))
        return type("NewSession", (), {"session_id": self.sessions[-1].session_id})()

    async def prompt(self, *, session_id: str, prompt: list[object]) -> object:
        """Keep the message; on a session's first, write and commit a change."""
        session = next(each for each in self.sessions if each.session_id == session_id)
        session.messages.append("".join(str(getattr(block, "text", "")) for block in prompt))
        if len(session.messages) == 1:
            _commit_work(self.cwd, session_id)
        return type("Reply", (), {"stop_reason": "end_turn"})()


class _Connected:
    """An async context manager yielding one scripted connection."""

    def __init__(self, sessions: list[Session]) -> None:
        self.sessions = sessions

    async def __aenter__(self) -> ScriptedConnection:
        return ScriptedConnection(self.sessions)

    async def __aexit__(self, *exc: object) -> None:
        del exc


class _IssueBoard(FakeBoard):
    """A board whose one issue has a body the test can edit between attempts."""

    body = FIRST_BODY

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"external_id": external_id, "title": self.title, "body": self.body}


def _git(where: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=True)
    return done.stdout


def _commit_work(where: pathlib.Path, session_id: str) -> None:
    """Commit one file per session and leave the report, as a finished engine does."""
    (where / "docs" / f"{session_id}.md").write_text(f"Written in {session_id}.\n")
    _git(where, "add", f"docs/{session_id}.md")
    _git(where, "commit", "-m", "docs: Show prices with two decimals")
    report = {"schema": "dev-org.engine-report.v1", "intent": ["Prices."], "changed": [], "weak_points": []}
    (where / ".devorg").mkdir(exist_ok=True)
    (where / ".devorg" / "report.json").write_text(json.dumps(report))


@pytest.fixture
def attempts(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> tuple[DeliveryRunner, list[Session]]:
    """A runner whose engine is the ACP adapter over a scripted connection."""
    workspace = tmp_path
    _git(workspace, "init", "-b", "main")
    _git(workspace, "config", "user.email", "test@dev-org.local")
    _git(workspace, "config", "user.name", "dev-org test")
    (workspace / "docs").mkdir()
    (workspace / "docs" / "README.md").write_text("Docs root.\n")
    _git(workspace, "add", ".")
    _git(workspace, "commit", "-m", "init")
    sessions: list[Session] = []
    adapter = AcpAdapter(command="scripted-acp", version="test")
    monkeypatch.setattr(adapter, "_connection", lambda: _Connected(sessions))

    async def wait_for_turn(*, workspace: str, session_done: object, **kwargs: object) -> str:
        del kwargs
        await session_done  # type: ignore[misc]
        return _git(pathlib.Path(workspace), "rev-parse", "HEAD").strip()

    monkeypatch.setattr(adapter, "_wait_and_commit", wait_for_turn)
    monkeypatch.setattr(
        subjects,
        "normalize_engine_subjects",
        lambda where, _git_run: _git(pathlib.Path(where), "rev-parse", "HEAD"),
    )
    board = _IssueBoard(title="Prices show two decimals everywhere")
    gateway = FakeGateway(board=board, git=FakeGit())
    runner = DeliveryRunner(workspace=workspace, gateway=gateway, engine=adapter, engine_budget_s=30)
    return runner, sessions


def _briefs(session: Session) -> list[str]:
    return [message for message in session.messages if message.startswith(BRIEF_START)]


def test_one_attempt_sends_exactly_one_brief_as_its_first_message(
    attempts: tuple[DeliveryRunner, list[Session]],
) -> None:
    runner, sessions = attempts

    runner.deliver(external_id="GH-13")

    assert len(sessions) == 1
    assert sessions[0].messages[0].startswith(BRIEF_START)
    assert len(_briefs(sessions[0])) == 1


def test_a_second_attempt_starts_with_one_brief_written_fresh(
    attempts: tuple[DeliveryRunner, list[Session]],
) -> None:
    """The retry opens its own session with one brief, read from the issue as it stands then."""
    runner, sessions = attempts
    runner.deliver(external_id="GH-13")
    runner.gateway.board.body = SECOND_BODY  # type: ignore[attr-defined]

    runner.deliver(external_id="GH-13")

    assert [len(_briefs(session)) for session in sessions] == [1, 1]
    retry = sessions[1].messages[0]
    assert retry.startswith(BRIEF_START)
    assert SECOND_BODY in retry
    assert FIRST_BODY not in retry


def test_the_brief_has_the_parts_del_e18_names_in_that_order(
    attempts: tuple[DeliveryRunner, list[Session]],
) -> None:
    """The issue and its title, then its body word for word, then how to work.

    How to work holds, in DEL-E18's order, the instruction to commit as you
    go and the one to leave the report. The engine's time is named too.
    """
    runner, sessions = attempts

    runner.deliver(external_id="GH-13")

    brief = sessions[0].messages[0]
    assert "Budget: " in brief
    parts = (
        "GH-13",
        "Prices show two decimals everywhere",
        FIRST_BODY,
        "commit each one yourself",
        ".devorg/report.json",
    )
    places = [brief.find(part) for part in parts]
    assert -1 not in places, dict(zip(parts, places, strict=True))
    assert places == sorted(places)
