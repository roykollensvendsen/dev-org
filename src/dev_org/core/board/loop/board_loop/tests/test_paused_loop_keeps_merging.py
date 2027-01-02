"""A loop paused by a provider refusal still merges and still takes approve and answer (DEL-R20, issue #6544).

The pause of issue #5443 holds only the pick. These tests pause a loop with a
stand-in refusal, kept on disk as ``dev-org start`` finds it, and show that
one look still arms a green pull request through the real merge service on a
fake GitHub, and that ``dev-org approve`` and ``dev-org answer`` both succeed
while the loop stays paused.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from test_cli_merge_paths import FakeAdapter, _pr

from dev_org import cli
from dev_org.adapters.agents.protocol import ATTEMPT_ENV
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.merge.gate import merge_pass
from dev_org.core.plan.slices.split.tests.split_board import timeout_board
from dev_org.entries.cli import durable_store
from dev_org.entries.commands import approve as approve_command
from dev_org.entries.commands import merge as merge_command
from dev_org.entries.commands import status as status_module
from dev_org.entries.commands.message import message_wiring
from dev_org.foundation.state.models import Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop import service
from dev_org.service.loop.loop_control.refusal_pause import RefusalPauseFile
from dev_org.service.loop.loop_wiring import merge_gateway

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

NO_CREDIT = "Error code: 402 - Insufficient credits. Add more using https://example.test/credits"
NOW = datetime(2027, 1, 1, 9, 0, tzinfo=UTC)

type Events = list[tuple[str, dict[str, object]]]


class _Sink:
    """The worker's session an answer is delivered to."""

    def __init__(self) -> None:
        self.delivered: list[str] = []

    def deliver_message(
        self, message_id: str, sender: str, recipient: str, task_id: str, payload: str
    ) -> None:
        del message_id, sender, recipient, task_id
        self.delivered.append(payload)


@pytest.fixture
def operator(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Play the operator, and keep the merge state, trace and pause in the test folder."""
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _command: None)
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness-state.json")
    return tmp_path


class _StandInRefusal:
    """A provider's refusal for lack of credit, with no reset time, as a delivery would carry it."""

    def __init__(self) -> None:
        self.reason = "no_credit"
        self.words = NO_CREDIT
        self.resets_at: datetime | None = None


def _paused_loop(
    state: Path, events: Events, delivered: list[str], merge: Callable[[], object] | None = None
) -> BoardLoop:
    """A loop with one ready issue, paused by a stand-in refusal kept where ``dev-org start`` looks."""

    def deliver(issue: BoardIssue) -> object:
        delivered.append(issue.external_id)
        return "delivered"

    loop = BoardLoop(
        fetch=lambda: [BoardIssue(external_id="1", title="Issue 1", body="", labels=frozenset({"ready"}))],
        deliver=deliver,
        select_fn=lambda candidates, *_args, **_kwargs: candidates[0] if candidates else None,
        max_concurrent=1,
        on_event=lambda kind, payload: events.append((kind, payload)),
        merge_pass=merge,
    )
    kept = RefusalPauseFile(state)
    loop.provider_pause.store, loop.provider_pause.lifted = kept.store, kept.lifted
    loop.provider_pause.refused(_StandInRefusal(), lambda kind, payload: events.append((kind, payload)))
    return loop


def _still_paused(loop: BoardLoop, state: Path, events: Events) -> None:
    """The pause stands in memory and on disk, and no resume was written."""
    assert loop.provider_pause.is_open
    assert RefusalPauseFile(state).read() is not None
    assert [kind for kind, _ in events].count("loop.paused") == 1
    assert "loop.resumed" not in [kind for kind, _ in events]


def test_a_paused_look_merges_a_green_pull_request_and_starts_no_attempt(
    operator: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One look on a paused loop arms the green PR through the merge service, and delivers nothing."""
    adapter = FakeAdapter([_pr("5")])
    monkeypatch.setattr(merge_gateway, "merge_adapter", lambda _repo: adapter)
    monkeypatch.setattr(merge_gateway, "merge_gateway", lambda given, **_kw: given)
    args = argparse.Namespace(repo="owner/repo", state=operator / "merge-state.json")
    assert merge_command.merge(argparse.Namespace(**vars(args), shadow=0)) == 0  # past the shadow period
    events: Events = []
    delivered: list[str] = []
    loop = _paused_loop(operator, events, delivered, merge=lambda: merge_command.merge(args))

    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)

    assert adapter.armed == ["5"]
    assert delivered == []
    assert "loop.picked" not in [kind for kind, _ in events]
    _still_paused(loop, operator, events)


def _question_store() -> tuple[InMemoryStore, Task]:
    """A log with one open question from the worker on issue 15."""
    store = InMemoryStore()
    task = Task(id="t-15", organization_id="o-1", project_id="p-1", external_id="15", title="issue 15")
    store.save_task(task)
    payload = {
        "from_role": "worker",
        "to_role": "operator",
        "text": "which provider?",
        "message_id": "msg-q1",
    }
    store.append_event(
        Event(
            id="ev-q1",
            event_type="task.question",
            organization_id="o-1",
            project_id="p-1",
            task_id=task.id,
            source="channel:worker",
            occurred_at=NOW,
            recorded_at=NOW,
            payload={**payload, "in_reply_to": None},
        )
    )
    return store, task


def test_approve_and_answer_succeed_on_a_paused_loop_and_leave_it_paused(
    operator: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both commands do their work while the loop is paused, and its next look still starts nothing."""
    events: Events = []
    delivered: list[str] = []
    loop = _paused_loop(operator, events, delivered)
    board = timeout_board()
    monkeypatch.setattr(approve_command, "_board_for", lambda _repo: board)
    store, task = _question_store()
    sink = _Sink()
    monkeypatch.setattr(durable_store, "open_store", lambda: store)
    monkeypatch.setattr(message_wiring, "delivery_sink", lambda: sink)
    monkeypatch.setattr(status_module, "issue_now", lambda _n: status_module.IssueNow(lines=[], needs_you=0))

    approved = cli.main(["approve", "16", "--repo", "owner/repo"])
    answered = cli.main(["answer", "15", "Use the card provider."])
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)

    assert (approved, answered) == (0, 0)
    assert "needs:split" not in board.labels_of(16)  # the split was carried out
    assert store.events_for_task(task.id)[-1].event_type == "task.answer"
    assert sink.delivered == ["Use the card provider."]
    assert delivered == []
    _still_paused(loop, operator, events)
