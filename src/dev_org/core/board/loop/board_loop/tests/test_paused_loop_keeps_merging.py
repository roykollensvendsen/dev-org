"""A loop paused by a refused provider key still merges and takes approve and answer (DEL-R20, issue #6828).

The pause of issue #5443 holds only the pick. Here the provider refuses the
key on the loop's first delivery, so the loop pauses the way it does in a
real run, and the pause is kept on disk where ``dev-org start`` finds it.
The tests then show three things: a look still arms a green pull request
through the real merge service on a fake GitHub and starts no attempt;
``dev-org approve`` and ``dev-org answer`` do on a paused loop exactly what
they do on a running one; and neither command resumes the loop. Each test
counts the arming, so it fails when a paused look skips the merge pass.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
from typing import TYPE_CHECKING, NamedTuple

import pytest
from test_cli_merge_paths import FakeAdapter, _pr

from dev_org import cli
from dev_org.adapters.agents.protocol import ATTEMPT_ENV
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.failures.provider_refusal import ProviderRefusedError, provider_refusal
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

NO_KEY = "Error code: 401 - invalid x-api-key"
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


@pytest.fixture
def github(operator: Path, monkeypatch: pytest.MonkeyPatch) -> FakeAdapter:
    """A fake GitHub with no pull request yet, past the merge service's shadow period."""
    adapter = FakeAdapter([])
    monkeypatch.setattr(merge_gateway, "merge_adapter", lambda _repo: adapter)
    monkeypatch.setattr(merge_gateway, "merge_gateway", lambda given, **_kw: given)
    assert merge_command.merge(argparse.Namespace(**vars(_merge_args(operator)), shadow=0)) == 0
    return adapter


def _merge_args(state: Path) -> argparse.Namespace:
    """What ``dev-org merge`` is called with on every look."""
    return argparse.Namespace(repo="owner/repo", state=state / "merge-state.json")


class _Run(NamedTuple):
    """A loop and what it wrote and tried to deliver."""

    loop: BoardLoop
    events: Events
    delivered: list[str]


def _ready(number: int) -> BoardIssue:
    return BoardIssue(external_id=str(number), title=f"Issue {number}", body="", labels=frozenset({"ready"}))


def _loop(state: Path) -> _Run:
    """A loop over two ready issues that merges every look; the provider refuses its key."""
    events: Events = []
    delivered: list[str] = []
    refusal = provider_refusal(NO_KEY)
    assert refusal is not None

    def deliver(issue: BoardIssue) -> object:
        delivered.append(issue.external_id)
        raise ProviderRefusedError(refusal)

    loop = BoardLoop(
        fetch=lambda: [_ready(1), _ready(2)],
        deliver=deliver,
        select_fn=lambda candidates, *_args, **_kwargs: candidates[0] if candidates else None,
        max_concurrent=1,
        on_event=lambda kind, payload: events.append((kind, payload)),
        merge_pass=lambda: merge_command.merge(_merge_args(state)),
    )
    kept = RefusalPauseFile(state)
    loop.provider_pause.store, loop.provider_pause.lifted = kept.store, kept.lifted
    return _Run(loop, events, delivered)


def _one_look(run: _Run) -> None:
    run.loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)


def _paused_loop(state: Path) -> _Run:
    """A loop whose first delivery the provider refused for its key, so it is paused."""
    run = _loop(state)
    _one_look(run)
    assert run.delivered == ["1"]
    _still_paused(run, state)
    return run


def _still_paused(run: _Run, state: Path) -> None:
    """The pause stands in memory and on disk, it was written once, and no resume was written."""
    kinds = [kind for kind, _ in run.events]
    assert run.loop.provider_pause.is_open
    assert RefusalPauseFile(state).read() is not None
    assert [p["reason"] for kind, p in run.events if kind == "loop.paused"] == ["no_access"]
    assert "loop.resumed" not in kinds


def test_a_paused_look_merges_a_green_pull_request_and_starts_no_attempt(
    operator: Path, github: FakeAdapter
) -> None:
    """After a refused key, one look arms the green PR through the merge service and delivers nothing."""
    run = _paused_loop(operator)
    github.prs.append(_pr("5"))

    _one_look(run)

    assert github.armed == ["5"]
    assert run.delivered == ["1"]  # the ready issue 2 was not started
    assert [p["external_id"] for kind, p in run.events if kind == "loop.picked"] == ["1"]
    _still_paused(run, operator)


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


class _Done(NamedTuple):
    """What the two owner commands returned and changed."""

    codes: tuple[int, int]
    split_labels: frozenset[str]
    answer_events: tuple[str, ...]
    answer_delivered: tuple[str, ...]


def _owner_commands(monkeypatch: pytest.MonkeyPatch, after: Callable[[], None]) -> _Done:
    """Run ``dev-org approve 16`` and ``dev-org answer 15`` on fresh fakes, calling ``after`` after each."""
    board = timeout_board()
    monkeypatch.setattr(approve_command, "_board_for", lambda _repo: board)
    store, task = _question_store()
    sink = _Sink()
    monkeypatch.setattr(durable_store, "open_store", lambda: store)
    monkeypatch.setattr(message_wiring, "delivery_sink", lambda: sink)
    monkeypatch.setattr(status_module, "issue_now", lambda _n: status_module.IssueNow(lines=[], needs_you=0))
    approved = cli.main(["approve", "16", "--repo", "owner/repo"])
    after()
    answered = cli.main(["answer", "15", "Use the card provider."])
    after()
    events = tuple(event.event_type for event in store.events_for_task(task.id))
    return _Done((approved, answered), frozenset(board.labels_of(16)), events, tuple(sink.delivered))


def _look_merges_a_new_pr(run: _Run, state: Path, github: FakeAdapter) -> Callable[[], None]:
    """A step that opens a new green PR, takes one look, and checks it was armed and the loop stays paused."""
    numbers = iter(("5", "6"))

    def look() -> None:
        number = next(numbers)
        github.prs.append(_pr(number))
        before = len(github.armed)
        _one_look(run)
        assert number in github.armed[before:]
        _still_paused(run, state)

    return look


def test_approve_and_answer_on_a_paused_loop_do_what_they_do_on_a_running_one_and_never_resume(
    operator: Path, github: FakeAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both commands change the same on a paused loop as on a running one, and each look still merges."""
    running = _owner_commands(monkeypatch, lambda: None)  # no pause on disk or in memory yet
    run = _paused_loop(operator)

    paused = _owner_commands(monkeypatch, _look_merges_a_new_pr(run, operator, github))

    assert paused == running
    assert paused.codes == (0, 0)
    assert "needs:split" not in paused.split_labels  # the split was carried out
    assert paused.answer_events[-1] == "task.answer"
    assert paused.answer_delivered == ("Use the card provider.",)
    assert {"5", "6"} <= set(github.armed)  # the look after approve armed 5, the look after answer 6
    assert run.delivered == ["1"]
    _still_paused(run, operator)
