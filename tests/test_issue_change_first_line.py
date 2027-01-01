"""A command that changes one issue says what was done, then shows the issue (CLI-R25).

``say`` and ``answer`` run through the parser against one in-memory log. The
status view reads that log and a held board, so the issue's two lines (CLI-R10)
are the lines ``status`` would draw for it after the change.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.adapters.agents.protocol import ATTEMPT_ENV
from dev_org.core.board.issues import status_door
from dev_org.entries.cli import durable_store
from dev_org.entries.commands import answer as answer_module
from dev_org.entries.commands import status as status_module
from dev_org.entries.commands.message import message_wiring
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue
from dev_org.service.delivery import steer
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    from collections.abc import Mapping

NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC).astimezone()
WORDS = "Keep the currency symbol in front of the amount."
ANSWER = "Use the card provider's own invoice product."
FIRST_LINE = re.compile(r"^(said to|answered) #1[35] at \d\d:\d\d\b")

TITLES = {
    "13": "Prices show two decimals everywhere",
    "15": "Choose between card and invoice at checkout",
    "17": "The order confirmation e-mail shows the delivery date",
}


def _issue(number: str, *labels: str) -> BoardIssue:
    """One open delivery issue on the board."""
    return BoardIssue(
        external_id=number,
        title=TITLES.get(number, "Pick a font"),
        labels=frozenset({"type:delivery", "prio:2", *labels}),
        body=f"## Expected files\n\n- src/shop/f{number}.py\n",
    )


BOARD = [_issue("13", "ready"), _issue("15", "ready"), _issue("17", "ready")]

#: How long ago each running issue last showed a sign of life: 13 is running, 17 is quiet.
LAST_SIGN = {"13": timedelta(seconds=20), "17": timedelta(minutes=11)}


class _Engine:
    """An engine session that takes the words and answers a receipt."""

    def __init__(self) -> None:
        """Nothing sent yet."""
        self.sent: list[tuple[str, str]] = []

    def steer(self, *, session_id: str, text: str) -> str:
        """Take the words."""
        self.sent.append((session_id, text))
        return "msg-1"


class _Sink:
    """A delivery sink that takes every message."""

    def deliver_message(
        self, message_id: str, sender: str, recipient: str, task_id: str, payload: str
    ) -> None:
        """Take one message."""
        del message_id, sender, recipient, task_id, payload


def _task(number: str) -> Task:
    """The stored task of one issue."""
    return Task(id=f"t-GH-{number}", organization_id="o-1", project_id="p-1", external_id=number, title="")


def _event(task: Task, kind: str, payload: Mapping[str, object], *, ago: timedelta) -> Event:
    """One event of the task's running attempt, ``ago`` before now."""
    at = NOW - ago
    return Event(
        id=f"ev-{kind}-{task.external_id}",
        event_type=kind,
        organization_id="o-1",
        project_id="p-1",
        task_id=task.id,
        attempt_id=f"a-{task.external_id}",
        source="acp",
        occurred_at=at,
        recorded_at=at,
        payload=dict(payload),
    )


def _running(store: InMemoryStore, number: str, last_sign: timedelta) -> None:
    """A running attempt of the issue, with an engine session and its newest sign of life."""
    task = _task(number)
    store.save_task(task)
    started = NOW - timedelta(minutes=15)
    attempt = Attempt(id=f"a-{number}", task_id=task.id, started_at=started)
    store.save_attempt(attempt)
    session = {"engine_session_id": f"ses-{number}"}
    store.append_event(_event(task, "session.started", session, ago=timedelta(minutes=15)))
    store.append_event(_event(task, "work.edited", {"files": 1}, ago=last_sign))


def _log() -> InMemoryStore:
    """Issues 13 and 17 run with engine sessions; issue 15 waits on a question."""
    store = InMemoryStore()
    for number, last_sign in LAST_SIGN.items():
        _running(store, number, last_sign)
    asking = _task("15")
    store.save_task(asking)
    question = {"from_role": "worker", "to_role": "operator", "text": "which?", "message_id": "q1"}
    store.append_event(_event(asking, "task.question", question, ago=timedelta(minutes=5)))
    return store


@pytest.fixture
def log(monkeypatch: pytest.MonkeyPatch) -> InMemoryStore:
    """One log that the commands write and the status view reads, at a held moment."""
    store = _log()
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.delenv("COLUMNS", raising=False)
    monkeypatch.setattr(durable_store, "open_store", lambda: store)
    monkeypatch.setattr(message_wiring, "delivery_sink", _Sink)
    monkeypatch.setattr(steer, "SessionSteer", _Engine)
    monkeypatch.setattr(answer_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_board", lambda _repo: list(BOARD))
    monkeypatch.setattr(status_module, "_store", lambda: store)
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: False))
    return store


def _status_lines(capsys: pytest.CaptureFixture[str], number: str) -> list[str]:
    """The two lines ``status`` draws for one issue now."""
    assert cli.main(["status"]) == 0
    lines = capsys.readouterr().out.splitlines()
    at = next(i for i, line in enumerate(lines) if line.endswith(f"#{number} {TITLES[number]}"))
    return lines[at : at + 2]


def _last_sign(store: InMemoryStore, number: str) -> datetime | None:
    """The newest sign of life the status view reads for the issue's attempt: what ``seen`` counts from."""
    events = store.events_for_attempt(f"a-{number}")
    return max(e.occurred_at for e in events if status_door.is_sign_of_life(e.event_type))


def test_say_prints_what_was_done_then_the_issue_then_the_words(
    log: InMemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: what was done at HH:MM, the issue's two lines, then the words on an indented line."""
    assert cli.main(["say", "13", WORDS]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert FIRST_LINE.match(lines[0]), lines
    assert lines[0].startswith("said to #13 at ")
    assert lines[1:3] == _status_lines(capsys, "13")
    assert "#13 Prices show two decimals everywhere" in lines[1]
    assert lines[2].startswith("  running")
    assert lines[3:] == ["  the session has your words:", f'  "{WORDS}"']
    said = [e for e in log.events_for_task("t-GH-13") if e.event_type == "operator.said"]
    assert [e.payload["text"] for e in said] == [WORDS]


def test_seen_stays_the_same_after_say(log: InMemoryStore, capsys: pytest.CaptureFixture[str]) -> None:
    """AC2: the operator's words are no sign of life, so ``seen`` does not move.

    Issue 17 was last seen 11 minutes ago, so it reads quiet. Words that
    counted as a sign of life would move ``seen`` to now and make it running.
    """
    before = _status_lines(capsys, "17")
    seen_before = _last_sign(log, "17")
    assert before[1].startswith("  quiet")
    assert cli.main(["say", "17", WORDS]) == 0
    said = capsys.readouterr().out.splitlines()
    assert said[1:3] == before
    assert _last_sign(log, "17") == seen_before == NOW - LAST_SIGN["17"]
    assert _status_lines(capsys, "17") == before


def test_say_with_nothing_running_changes_nothing_and_exits_1(
    log: InMemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Words for an issue with no running attempt are refused, and nothing is recorded."""
    assert cli.main(["say", "15", WORDS]) == 1
    assert "nothing runs on #15" in capsys.readouterr().err
    assert not [e for e in log.events_for_task("t-GH-15") if e.event_type == "operator.said"]


@pytest.mark.usefixtures("log")
@pytest.mark.parametrize(("waiting", "ending"), [(False, "0 need you now"), (True, "1 needs you now")])
def test_answer_prints_the_same_shape_and_ends_with_the_count(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    *,
    waiting: bool,
    ending: str,
) -> None:
    """AC3: what was done, the issue's two lines, the answer read back, then the count, also 0."""
    if waiting:
        monkeypatch.setattr(status_module, "_board", lambda _repo: [*BOARD, _issue("16", "needs:human")])
    assert cli.main(["answer", "15", ANSWER]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert FIRST_LINE.match(lines[0]), lines
    assert lines[0].startswith("answered #15 at ")
    assert lines[1:3] == _status_lines(capsys, "15")
    assert "#15 Choose between card and invoice at checkout" in lines[1]
    assert lines[3:5] == ["  your answer:", f'  "{ANSWER}"']
    assert lines[5:] == [ending]
