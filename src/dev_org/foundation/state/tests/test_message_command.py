"""What ``dev-org message`` records, prints and refuses, through the real command line (issue #2987)."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from dev_org import cli
from dev_org.adapters.agents.quality_python import complexity
from dev_org.entries.cli import durable_store
from dev_org.entries.commands import answer as answer_command
from dev_org.entries.commands import message
from dev_org.entries.commands.message import message_wiring
from dev_org.foundation.state.models import Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.service.loop import service

#: The most paths one function may have.
_LIMIT = 10
TASK = "t-GH-2987"
TEXT = "Which file holds the limit?"


@dataclass
class Channel:
    """The log behind the command, and the messages that reached the recipient's session."""

    store: InMemoryStore = field(default_factory=InMemoryStore)
    delivered: list[tuple[str, str]] = field(default_factory=list)

    def deliver_message(
        self, message_id: str, sender: str, recipient: str, task_id: str, payload: str
    ) -> None:
        """Take a message as a running session would."""
        del message_id, sender, task_id
        self.delivered.append((recipient, payload))

    def only_event(self) -> Event:
        """The one event the command wrote."""
        (event,) = self.store.events_for_task(TASK)
        return event


@pytest.fixture
def channel(monkeypatch: pytest.MonkeyPatch) -> Channel:
    """A log that holds one task, and a session that takes what is sent to it."""
    double = Channel()
    double.store.save_task(Task(id=TASK, organization_id="o-1", project_id="p-1", title="A task"))
    monkeypatch.setattr(durable_store, "open_store", lambda: double.store)
    monkeypatch.setattr(message_wiring, "delivery_sink", lambda: double)
    return double


def _roles(event: Event) -> tuple[object, object]:
    """Who sent the message, and to whom."""
    return event.payload["from_role"], event.payload["to_role"]


def test_a_question_is_recorded_delivered_and_reported(
    channel: Channel, capsys: pytest.CaptureFixture[str]
) -> None:
    """A question between two named roles reaches the log and the session, and its id is printed."""
    sent = ["--from", "reviewer", "--to", "builder", "--kind", "question", "--text", TEXT]

    assert cli.main(["message", "--task", TASK, *sent]) == 0

    event = channel.only_event()
    assert (event.event_type, event.causation_id) == ("task.question", None)
    assert _roles(event) == ("reviewer", "builder")
    assert event.payload["text"] == TEXT
    assert channel.delivered == [("builder", TEXT)]
    assert capsys.readouterr() == (f"dev-org message: task.question for {TASK} ({event.id}).\n", "")


def test_message_commands_get_their_sink_from_the_wiring(channel: Channel) -> None:
    """The message and answer commands ask the wiring for the sink; the service keeps none."""
    sent = ["--to", "builder", "--kind", "question", "--text", TEXT]

    assert cli.main(["message", "--task", TASK, *sent]) == 0

    assert channel.delivered == [("builder", TEXT)]
    assert not hasattr(service, "_delivery_sink")
    for command in (message, answer_command):
        assert "message_wiring.delivery_sink()" in Path(str(command.__file__)).read_text(encoding="utf-8")


def test_an_answer_is_tied_to_its_question(channel: Channel, capsys: pytest.CaptureFixture[str]) -> None:
    """An answer names the question it replies to, so the thread can be followed."""
    sent = ["--from", "builder", "--to", "reviewer", "--kind", "answer", "--reply-to", "msg-1"]

    assert cli.main(["message", "--task", TASK, *sent, "--text", "The first one."]) == 0

    event = channel.only_event()
    assert (event.event_type, event.causation_id) == ("task.answer", "msg-1")
    assert event.payload["in_reply_to"] == "msg-1"
    assert _roles(event) == ("builder", "reviewer")
    assert channel.delivered == [("reviewer", "The first one.")]
    assert capsys.readouterr() == (f"dev-org message: task.answer for {TASK} ({event.id}).\n", "")


def test_an_answer_without_its_question_is_sent_as_a_question(channel: Channel) -> None:
    """With no question to tie it to, the message goes out as a question."""
    assert cli.main(["message", "--task", TASK, "--kind", "answer", "--text", TEXT]) == 0

    assert channel.only_event().event_type == "task.question"


def test_the_defaults_are_a_question_from_the_operator_to_the_worker(channel: Channel) -> None:
    """Only the task is given: the operator asks the worker, with an empty text."""
    assert cli.main(["message", "--task", TASK]) == 0

    event = channel.only_event()
    assert event.event_type == "task.question"
    assert _roles(event) == ("operator", "worker")
    assert channel.delivered == [("worker", "")]


@dataclass(frozen=True)
class _Refusal:
    """One message that cannot be sent: what was typed, and what the command answers."""

    arguments: tuple[str, ...]
    code: int
    out: str = ""
    err: str = ""
    log_is_readable: bool = True


_UNKNOWN_TASK = _Refusal(
    arguments=("--task", "t-GH-1"),
    code=0,
    out="dev-org message: no task t-GH-1 in the durable log.\n",
)
_HANDOVER = _Refusal(
    arguments=("--task", TASK, "--kind", "handover"),
    code=1,
    out="dev-org message: a handover needs the receiving engine; use the handover command\n",
)
_UNREADABLE_LOG = _Refusal(
    arguments=("--task", TASK),
    code=3,
    err=(
        "error: the log cannot be read\n"
        "  why:  the durable log store is unreachable\n"
        "  next: dev-org doctor\n"
    ),
    log_is_readable=False,
)


@pytest.mark.parametrize(
    "refusal",
    [
        pytest.param(_UNKNOWN_TASK, id="unknown task"),
        pytest.param(_HANDOVER, id="handover"),
        pytest.param(_UNREADABLE_LOG, id="unreadable log"),
    ],
)
def test_a_message_that_cannot_be_sent_says_why_and_sends_nothing(
    channel: Channel,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    refusal: _Refusal,
) -> None:
    """Each refusal keeps its words, its stream and its exit code, and leaves no message behind."""
    if not refusal.log_is_readable:
        monkeypatch.setattr(durable_store, "open_store", lambda: None)

    assert cli.main(["message", *refusal.arguments]) == refusal.code

    assert capsys.readouterr() == (refusal.out, refusal.err)
    assert channel.store.all_events() == []
    assert channel.delivered == []


def _over_the_limit(source: str) -> dict[str, int]:
    """The functions with too many paths, counted as the project's quality measure counts them."""
    functions = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)]
    counts = {node.name: complexity(node) for node in functions}
    return {name: count for name, count in counts.items() if count > _LIMIT}


def test_no_step_of_the_command_is_over_complexity_ten() -> None:
    """Every function of the command is within the limit, and one that is not would be named."""
    source = Path(message.__file__).read_text(encoding="utf-8")
    branches = "".join(f"    if x == {n}:\n        return {n}\n" for n in range(_LIMIT))

    assert _over_the_limit(source) == {}
    assert _over_the_limit(f"{source}\n\ndef grown(x):\n{branches}") == {"grown": _LIMIT + 1}
