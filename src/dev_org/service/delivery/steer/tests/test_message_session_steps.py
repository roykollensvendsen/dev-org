"""The steps of ``dev-org message`` and ``dev-org session``, each on its own (issue #2991)."""

from __future__ import annotations

import argparse
import pathlib

import pytest

from dev_org import cli
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.run.sessions.message_channel import MessageChannel
from dev_org.entries.cli import durable_store
from dev_org.entries.cli.cli_shell import CliError, Exit
from dev_org.entries.commands import message, session
from dev_org.entries.commands.message import message_wiring
from dev_org.foundation.state.models import Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.support import issued_tokens
from dev_org.service.delivery import session_history_wiring, steer

ROOT = pathlib.Path(__file__).resolve().parents[6]
TASK = "t-GH-2991"
RECORD: dict[str, object] = {
    "session_id": "ses-1",
    "engine": "acp",
    "organization_id": "o-1",
    "project_id": "p-1",
}


class _Sink:
    """A running session that takes every message."""

    def deliver_message(self, *_message: str) -> None:
        """Take the message and say nothing."""


class _History:
    """An engine's history that renders two lines for any session."""

    def __init__(self, *, store: object) -> None:
        self.store = store

    def render(self, session_id: str) -> list[str]:
        """Two lines that name the session asked for."""
        return [f"{session_id}: hello", f"{session_id}: done"]


def _task() -> Task:
    return Task(id=TASK, organization_id="o-1", project_id="p-1", title="A task")


def _caller(project_id: str) -> argparse.Namespace:
    """The operator ``roy``, asking from one project."""
    return argparse.Namespace(actor_id="roy", organization_id="o-1", project_id=project_id, role="operator")


@pytest.fixture
def _operator_proven(monkeypatch: pytest.MonkeyPatch) -> None:
    """The operator ``roy`` holds an issued token."""
    monkeypatch.setenv(issued_tokens.OPERATOR_ENV, issued_tokens.issue("session", "ses-roy", actor_id="roy"))


@pytest.mark.parametrize(
    ("kind", "reply_to", "event_type"),
    [
        ("question", "", "task.question"),
        ("answer", "msg-1", "task.answer"),
        ("answer", "", "task.question"),
    ],
)
def test_the_send_step_answers_only_when_it_names_the_question(
    kind: str, reply_to: str, event_type: str
) -> None:
    """The step picks an answer only when there is a question to tie it to."""
    channel = MessageChannel(store=InMemoryStore(), sink=_Sink())
    args = argparse.Namespace(kind=kind, reply_to=reply_to, from_role="", to_role="", text="Hello")

    event = message.send(channel, _task(), args)

    assert event.event_type == event_type
    assert (event.payload["from_role"], event.payload["to_role"]) == ("operator", "worker")


def test_the_message_command_refuses_a_handover_before_the_send_step(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A handover is refused with exit 1, and nothing is written to the log."""
    store = InMemoryStore()
    store.save_task(_task())
    monkeypatch.setattr(durable_store, "open_store", lambda: store)
    monkeypatch.setattr(message_wiring, "delivery_sink", _Sink)

    assert cli.main(["message", "--task", TASK, "--kind", "handover"]) == 1

    assert "a handover needs the receiving engine" in capsys.readouterr().out
    assert store.all_events() == []


def test_the_session_command_refuses_a_missing_task_before_any_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a task the command is a usage error, and the log is never read."""
    looked_up: list[str] = []
    monkeypatch.setattr(
        steer, "_session_record_for_task", lambda task_id, _attempt: looked_up.append(task_id)
    )

    with pytest.raises(CliError) as refusal:
        session.session(argparse.Namespace(task_id="", attempt_id=""))

    assert refusal.value.exit == Exit.USAGE
    assert refusal.value.message == "session needs a task"
    assert looked_up == []


@pytest.mark.parametrize(
    ("attempt_id", "line"),
    [
        ("", f"no engine session recorded for task {TASK}."),
        ("a-1", f"no engine session recorded  attempt a-1 for task {TASK}."),
    ],
)
def test_the_nothing_recorded_line_names_the_task_and_the_attempt(attempt_id: str, line: str) -> None:
    """The line is kept as it was, down to its double space before an attempt."""
    assert session.nothing_recorded(TASK, attempt_id) == line


def test_the_surface_step_refuses_only_an_engine_without_a_transcript() -> None:
    """An engine that serves history passes, and another is named in the refusal."""
    session.require_transcript_surface(TASK, RECORD)

    with pytest.raises(CliError) as refusal:
        session.require_transcript_surface(TASK, {**RECORD, "engine": "codex"})

    assert refusal.value.exit == Exit.UNREACHABLE
    assert refusal.value.why == "engine codex has no transcript surface here"


@pytest.mark.usefixtures("_operator_proven")
def test_the_scope_step_refuses_only_a_caller_from_another_project() -> None:
    """The task's own project passes, and another project is refused."""
    session.require_task_scope(_caller("p-1"), TASK, RECORD)

    with pytest.raises(CliError) as refusal:
        session.require_task_scope(_caller("p-999"), TASK, RECORD)

    assert refusal.value.exit == Exit.NOT_ALLOWED
    assert refusal.value.message == f"you may not read the transcript of {TASK}"


def test_the_print_step_prints_the_session_line_by_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every rendered line of the asked-for session reaches stdout, in order."""
    monkeypatch.setattr(session_history_wiring, "opencode_session_store", object)
    monkeypatch.setattr(session_history_wiring, "SessionHistory", _History)

    session.print_transcript("ses-1")

    assert capsys.readouterr().out == "ses-1: hello\nses-1: done\n"


def test_neither_command_has_a_function_over_complexity_ten() -> None:
    """The project's own measure finds no function over the limit, and no switched-off lint limit."""
    report = quality.measure(ROOT / "src/dev_org", adapter=PythonAdapter())
    modules = {entry["module"]: entry for entry in report["modules"]}

    for name in ("entries.commands.message", "entries.commands.session"):
        assert modules[name]["over_10"] == 0, modules[name]["complex"]
    assert modules["entries.commands.session"]["noqa"] == 0
