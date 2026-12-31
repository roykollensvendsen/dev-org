"""A command that changes one issue says what it did, then shows the issue (CLI-R25).

``say`` and ``answer`` print on their first line what was done and the local
time, then the issue's two lines as the overview draws them (CLI-R10), then
the operator's words read back on indented lines. The words are no sign of
life, so ``seen`` is the same after ``say`` as before it. ``answer`` ends with
how many items still need the operator, also when that is none.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from dev_org import cli, cli_view, steer
from dev_org.agents.protocol import ATTEMPT_ENV
from dev_org.commands import answer as answer_module
from dev_org.commands import durable_store, message_wiring
from dev_org.commands import say as say_module
from dev_org.commands import status as status_module
from dev_org.commands.status import show_gather, show_render
from dev_org.core.board import BoardIssue
from dev_org.state.models import Attempt, Event, Task
from dev_org.state.store import InMemoryStore

#: The moment the command runs: 09:31 local time on 2 December.
NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC).astimezone()
WORDS = "Keep the currency symbol in front of the amount."
FIRST_LINE = re.compile(r"^(said to|answered) #\d+ at \d\d:\d\d( \S+)?$")


class _Sink:
    """A delivery sink double that keeps nothing."""

    def deliver_message(self, *_args: object) -> None:
        """Take the delivery."""


def _event(task: Task, kind: str, at: datetime, attempt_id: str | None = None, **payload: object) -> Event:
    """One event on the task's timeline."""
    return Event(
        id=f"ev-{kind}-{at.timestamp()}",
        event_type=kind,
        organization_id=task.organization_id,
        project_id=task.project_id,
        task_id=task.id,
        attempt_id=attempt_id,
        source="test",
        occurred_at=at,
        recorded_at=at,
        payload=dict(payload),
    )


def _running_log() -> tuple[InMemoryStore, Task, Attempt]:
    """A log where issue 13 runs, its last sign of life 20 seconds ago."""
    store = InMemoryStore()
    task = Task(id="t-GH-13", organization_id="o-1", project_id="p-1", external_id="13", title="Prices")
    store.save_task(task)
    attempt = Attempt(id="a-13", task_id=task.id, status="running", started_at=NOW - timedelta(minutes=10))
    store.save_attempt(attempt)
    store.append_event(_event(task, "session.started", NOW - timedelta(seconds=20), attempt.id))
    return store, task, attempt


def _board(monkeypatch: pytest.MonkeyPatch, store: InMemoryStore, issues: list[BoardIssue]) -> None:
    """The overview reads this board and this log, at the fixed moment."""
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_board", lambda _repo: issues)
    monkeypatch.setattr(status_module, "_store", lambda: store)
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)


def _say_reaches(monkeypatch: pytest.MonkeyPatch, store: InMemoryStore) -> None:
    """The session is found and takes the words; the steering module writes its evidence here."""
    record = {"session_id": "ses-1", "organization_id": "o-1", "project_id": "p-1"}
    scope = SimpleNamespace(actor_id="roy", role="operator", organization_id="o-1", project_id="p-1")
    monkeypatch.setattr(say_module, "_now", lambda: NOW)
    monkeypatch.setattr(say_module, "_session_record", lambda _task_id: record)
    monkeypatch.setattr(say_module, "_permitted", lambda *_args: scope)
    monkeypatch.setattr(say_module, "_send", lambda *_args: "msg-1")
    monkeypatch.setattr(steer, "_evidence_store", lambda: store)


def _seen_on_show(monkeypatch: pytest.MonkeyPatch, store: InMemoryStore, issue: BoardIssue) -> str:
    """The ``seen`` that ``dev-org show 13`` prints for the issue, read a minute after ``NOW``."""
    monkeypatch.setattr(show_gather, "_now", lambda: NOW + timedelta(minutes=1))
    monkeypatch.setattr(show_gather, "_store", lambda: store)
    monkeypatch.setattr(show_gather, "_issue", lambda _repo, _number: issue)
    monkeypatch.setattr(show_gather, "_issue_of", lambda _number: issue)
    page = "\n".join(show_render.render(show_gather.gather("13", narrow=False)))
    match = re.search(r"seen [^,\n]+", page)
    assert match is not None, page
    return match.group(0)


def test_say_prints_what_was_done_then_the_issue_then_the_words(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store, _task, _attempt = _running_log()
    _board(monkeypatch, store, [BoardIssue(external_id="13", title="Prices", labels=frozenset({"ready"}))])
    _say_reaches(monkeypatch, store)

    assert cli.main(["say", "13", WORDS]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert FIRST_LINE.match(lines[0]), lines[0]
    assert lines[0].startswith(f"said to #13 at {cli_view.clock(NOW)}")
    assert lines[1].endswith("#13 Prices")
    assert lines[2].startswith("  running")
    assert lines[3:] == ["  the session has your words:", f'  "{WORDS}"']


def test_seen_is_the_same_after_say_as_before_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store, task, _attempt = _running_log()
    issue = BoardIssue(external_id="13", title="Prices", labels=frozenset({"ready"}))
    _board(monkeypatch, store, [issue])
    _say_reaches(monkeypatch, store)
    before = _seen_on_show(monkeypatch, store, issue)

    assert cli.main(["say", "13", WORDS]) == 0
    capsys.readouterr()

    assert {e.event_type for e in store.events_for_task(task.id)} >= {"steer.admitted", "steer.consumed"}
    assert _seen_on_show(monkeypatch, store, issue) == before == "seen 1m ago"


def _question_log() -> InMemoryStore:
    """A log where issue 15's worker asked the operator a question."""
    store = InMemoryStore()
    task = Task(id="t-GH-15", organization_id="o-1", project_id="p-1", external_id="15", title="Checkout")
    store.save_task(task)
    question = {"from_role": "worker", "to_role": "operator", "text": "which?", "message_id": "q1"}
    store.append_event(_event(task, "task.question", NOW - timedelta(minutes=1), **question))
    return store


def _answer_with(monkeypatch: pytest.MonkeyPatch, store: InMemoryStore, issues: list[BoardIssue]) -> None:
    """Run ``dev-org answer 15`` against this log and board."""
    _board(monkeypatch, store, issues)
    monkeypatch.setattr(durable_store, "open_store", lambda: store)
    monkeypatch.setattr(message_wiring, "delivery_sink", _Sink)
    monkeypatch.setattr(answer_module, "_now", lambda: NOW)
    assert cli.main(["answer", "15", "Use the card provider."]) == 0


@pytest.mark.parametrize(("others", "ending"), [(0, "0 need you now"), (1, "1 needs you now")])
def test_answer_prints_the_same_shape_and_ends_with_the_count(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], others: int, ending: str
) -> None:
    store = _question_log()
    issues = [BoardIssue(external_id="15", title="Checkout", labels=frozenset({"ready"}))]
    issues += [
        BoardIssue(external_id=str(20 + n), title="Asks", labels=frozenset({"needs:human"}))
        for n in range(others)
    ]
    _answer_with(monkeypatch, store, issues)

    lines = capsys.readouterr().out.splitlines()
    assert FIRST_LINE.match(lines[0]), lines[0]
    assert lines[0].startswith(f"answered #15 at {cli_view.clock(NOW)}")
    assert lines[1].endswith("#15 Checkout")
    assert re.match(r"^  (ready|waiting)", lines[2]), lines[2]
    assert lines[3:] == ["  your answer:", '  "Use the card provider."', ending]
