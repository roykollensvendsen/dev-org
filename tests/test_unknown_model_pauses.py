"""A model the provider does not know stops the attempt and pauses the loop (DEL-R53, issue #5647).

Before this change the attempt ended as failed, and the loop spent the next
issue's attempts on the same unknown model. These tests follow the engine's
error through the runner, the trace and the loop.
"""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
import threading
from typing import Self

import pytest

from dev_org.adapters.agents.acp.adapter import AcpAdapter
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.board_loop.out_of_credit import CreditWatch
from dev_org.core.delivery.failures.provider_refusal import ProviderRefusedError, provider_refusal
from dev_org.core.delivery.steps.delivery.tests.test_engine_error import FailingEngine, _runner, workspace
from dev_org.core.observe.log.log import PAUSE_WORDS
from dev_org.core.observe.views.views.needs import refusal_lines
from dev_org.entries.commands.work.credit_wiring import EngineErrors, watching
from dev_org.foundation.state.models import Attempt, Task
from dev_org.model.board.board import BoardIssue
from dev_org.model.contracts.adapter_contracts.engine import EngineError, ModelUnknownError
from dev_org.model.contracts.delivery_error import DeliveryError
from dev_org.model.results.attempt_count import counts_as_failure, failed_since_success, ledger_dir

__all__ = ["workspace"]

LOG_PAGE = pathlib.Path(__file__).parents[1] / "spec" / "surfaces" / "log.md"
WORDS = "the provider does not know the model 'ergo-1.0': model 'ergo-1.0' not found"


def _issue(number: int) -> BoardIssue:
    return BoardIssue(external_id=str(number), title=f"Issue {number}", body="", labels=frozenset({"ready"}))


def _end_one_attempt(
    workspace: pathlib.Path, words: str = WORDS
) -> tuple[ProviderRefusedError, list[dict[str, object]]]:
    """Run one delivery whose engine does not know the model; its error and its trace."""
    events: list[dict[str, object]] = []
    runner = _runner(workspace, FailingEngine(ModelUnknownError(words)), events.append)
    with pytest.raises(ProviderRefusedError) as ended:
        runner.deliver(external_id="GH-1")
    return ended.value, events


@pytest.mark.parametrize("words", [WORDS, "no such model: ergo-1.0"])
def test_an_unknown_model_ends_the_attempt_stopped_and_uncounted(workspace: pathlib.Path, words: str) -> None:
    """Whatever the error says, the attempt ends as stopped with its reason, and costs no attempt."""
    error, events = _end_one_attempt(workspace, words)

    assert error.reason == "stopped"
    assert error.refusal.reason == "model_unknown"
    (end,) = [e for e in events if e.get("event_type") == "delivery.ended"]
    payload = end["payload"]
    assert isinstance(payload, dict)
    assert payload["outcome"] == "stopped"
    assert "(model_unknown)" in str(payload["reason"])
    assert words in str(payload["reason"])
    assert not counts_as_failure(str(payload["reason"]))


def _failed_attempts(workspace: pathlib.Path) -> int:
    """The failed attempts the workspace's own ledger holds for the issue."""

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=workspace, check=True, capture_output=True, text=True
        ).stdout

    return failed_since_success(ledger_dir(git), "GH-1")


def test_an_unknown_model_leaves_the_count_of_failed_attempts_alone(workspace: pathlib.Path) -> None:
    """An ordinary engine error counts one failed attempt; an unknown model after it adds none."""
    with pytest.raises(DeliveryError):
        _runner(workspace, FailingEngine(EngineError("broken pipe")), lambda _event: None).deliver(
            external_id="GH-1"
        )
    assert _failed_attempts(workspace) == 1

    unknown = _runner(workspace, FailingEngine(ModelUnknownError(WORDS)), lambda _event: None)
    with pytest.raises(ProviderRefusedError) as ended:
        unknown.deliver(external_id="GH-1")

    assert ended.value.reason == "stopped"
    assert ended.value.refusal.reason == "model_unknown"
    assert _failed_attempts(workspace) == 1


def test_the_loop_pauses_once_and_starts_no_new_attempt(
    workspace: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """A delivery in its own process leaves only an exit code and its trace; the loop pauses on that."""
    _, attempt_events = _end_one_attempt(workspace)
    trace = tmp_path / "follow.jsonl"
    trace.touch()
    errors = EngineErrors(trace)
    errors.start_at_end()
    events: list[tuple[str, dict[str, object]]] = []
    delivered: list[str] = []

    def deliver(issue: BoardIssue) -> object:
        delivered.append(issue.external_id)
        trace.write_text("".join(f"{json.dumps(e, default=str)}\n" for e in attempt_events), encoding="utf-8")
        failure = "the delivery exited with 1"
        raise RuntimeError(failure)

    watch = CreditWatch(lambda _kind, _payload: None)
    loop = BoardLoop(
        fetch=lambda: [_issue(1), _issue(2)],
        deliver=watching(deliver, watch, errors, lambda _issue: "opencode"),
        select_fn=lambda candidates, *_args, **_kwargs: candidates[0] if candidates else None,
        max_concurrent=1,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    loop.run(max_cycles=4, sleep=lambda _s: None, interval_s=0)

    assert delivered == ["1"]
    (paused,) = [payload for kind, payload in events if kind == "loop.paused"]
    assert paused["reason"] == "model_unknown"
    assert WORDS in str(paused["error"])
    assert paused["resumes"] is None
    lines = refusal_lines([{"event_type": kind, "payload": payload} for kind, payload in events])
    assert "(model_unknown)" in lines[0]
    assert "name a model it knows on [project] model" in lines[1]


def _join_lanes() -> None:
    """Wait until every lane thread of the loop has ended and freed its lane."""
    for thread in threading.enumerate():
        if thread.name.startswith("dev-org-lane-"):
            thread.join(timeout=10)


def test_a_refusal_met_while_a_look_reads_the_board_holds_that_look() -> None:
    """The delivery fails after the look's pause check but before its start: still no second start.

    The look reads the board, and only then does the first delivery meet the
    refusal and free its lane, the interleaving that started a second
    delivery on 30.12 (issue #5949).
    """
    refusal = provider_refusal(WORDS)
    assert refusal is not None
    go = threading.Event()
    delivered: list[str] = []

    def deliver(issue: BoardIssue) -> object:
        delivered.append(issue.external_id)
        go.wait(timeout=10)
        raise ProviderRefusedError(refusal)

    def fetch() -> list[BoardIssue]:
        if delivered and not go.is_set():  # a later look, past its own pause check
            go.set()
            _join_lanes()
        return [_issue(1), _issue(2)]

    events: list[tuple[str, dict[str, object]]] = []
    loop = BoardLoop(
        fetch=fetch,
        deliver=deliver,
        select_fn=lambda candidates, *_args, **_kwargs: candidates[0] if candidates else None,
        max_concurrent=1,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    loop.run(max_cycles=3, sleep=lambda _s: None, interval_s=0)

    assert go.is_set()
    assert delivered == ["1"]
    assert [kind for kind, _ in events].count("loop.paused") == 1


class _RefusingConnection:
    """An engine connection whose provider does not know the model."""

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        del exc

    async def new_session(self, **_options: object) -> object:
        """Refuse the session with the provider's own words."""
        failure = "model 'ergo-1.0' not found"
        raise RuntimeError(failure)


def test_the_words_the_engine_adapter_writes_are_known_to_the_loop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The adapter that words the error and the module that reads it from the trace agree."""
    adapter = AcpAdapter(command="fake-acp", version="test", model="ergo-1.0")
    monkeypatch.setattr(adapter, "_connection", _RefusingConnection)
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="T")
    attempt = Attempt(id="a-1", task_id="t-1")
    with pytest.raises(ModelUnknownError) as refused:
        adapter.start_work(task=task, attempt=attempt, mandate="m", budget="1s", workspace=str(tmp_path))

    assert str(refused.value) == WORDS
    refusal = provider_refusal(str(refused.value))
    assert refusal is not None
    assert refusal.reason == "model_unknown"


def test_a_time_in_the_words_never_ends_the_pause() -> None:
    """Waiting cannot make a model known, so a moment in the provider's words is no reset time."""
    refusal = provider_refusal(f"{WORDS} at 2026-12-28T15:00:00Z")

    assert refusal is not None
    assert refusal.reason == "model_unknown"
    assert refusal.resets_at is None


def test_the_log_page_lists_the_code_with_the_words_the_code_prints() -> None:
    """The page's code table and the log's own words agree on ``model_unknown`` (LOG-R3)."""
    page = LOG_PAGE.read_text(encoding="utf-8")
    (paused,) = re.findall(r"^\| `loop\.paused` `reason` \| (.+) \|$", page, re.MULTILINE)
    (finished,) = re.findall(r"^\| `delivery\.finished` `reason` \| (.+) \|$", page, re.MULTILINE)

    listed = dict(re.findall(r"`([a-z_]+)`: `([^`]+)`", paused))
    assert listed["model_unknown"] == PAUSE_WORDS["model_unknown"]
    assert "`model_unknown`" in finished
