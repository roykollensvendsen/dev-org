"""A provider that refuses credit or the key stops the attempt and pauses the loop (DEL-R20, issue #5443).

Before this change the refusal was read as one more failure: the attempt
ended FAILED, the issue spent an attempt, and the loop went on to the next
issue, which failed the same way. These tests prove the attempt ends as
stopped with the provider's words, the issue keeps its attempts, the loop
starts nothing new while it still runs its upkeep, the status view lists the
refusal under NEEDS YOU, and a refusal that names its reset time resumes the
loop by itself at that time.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.board_loop.provider_pause import ProviderPause
from dev_org.core.delivery.failures.provider_refusal import ProviderRefusedError, provider_refusal
from dev_org.core.delivery.steps.delivery.tests.test_engine_error import FailingEngine, _runner, workspace
from dev_org.core.observe.views.views.needs import refusal_lines
from dev_org.entries.commands.work.credit_wiring import raise_refusal
from dev_org.model.board.board import BoardIssue
from dev_org.model.contracts.adapter_contracts.engine import EngineError
from dev_org.model.results.attempt_count import counts_as_failure

if TYPE_CHECKING:
    import pathlib

__all__ = ["workspace"]

NO_CREDIT = "Error code: 402 - Insufficient credits. Add more using https://example.test/credits"
NO_KEY = "Error code: 401 - invalid x-api-key"
LIMIT = "You've hit your limit, resets at 2026-12-28T15:00:00Z"
NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)


def _issue(number: int) -> BoardIssue:
    return BoardIssue(external_id=str(number), title=f"Issue {number}", body="", labels=frozenset({"ready"}))


class _Clock:
    """A wall clock a test moves by hand."""

    def __init__(self) -> None:
        self.at = NOW

    def __call__(self) -> datetime:
        return self.at


def _loop(
    deliver_error: Exception, events: list[tuple[str, dict[str, object]]], merges: list[int]
) -> BoardLoop:
    delivered: list[str] = []

    def deliver(issue: BoardIssue) -> object:
        delivered.append(issue.external_id)
        raise deliver_error

    loop = BoardLoop(
        fetch=lambda: [_issue(1), _issue(2)],
        deliver=deliver,
        select_fn=lambda candidates, *_args, **_kwargs: candidates[0] if candidates else None,
        max_concurrent=1,
        on_event=lambda kind, payload: events.append((kind, payload)),
        merge_pass=lambda: merges.append(1),
    )
    loop.delivered = delivered  # type: ignore[attr-defined]
    return loop


def test_a_refused_key_ends_the_attempt_stopped_with_the_providers_words(workspace: pathlib.Path) -> None:
    """The engine's refusal ends the attempt as stopped, uncounted, with the provider's words."""
    events: list[dict[str, object]] = []
    runner = _runner(workspace, FailingEngine(EngineError(NO_KEY)), events.append)

    with pytest.raises(ProviderRefusedError) as ended:
        runner.deliver(external_id="GH-78")

    assert ended.value.reason == "stopped"
    assert ended.value.refusal.reason == "no_access"
    (end,) = [e for e in events if e.get("event_type") == "delivery.ended"]
    payload = end["payload"]
    assert isinstance(payload, dict)
    assert payload["outcome"] == "stopped"
    assert NO_KEY in str(payload["reason"])
    assert not counts_as_failure(str(payload["reason"]))  # the issue keeps its attempts


def test_the_loop_pauses_after_a_refusal_and_lists_it_under_needs_you() -> None:
    """After one refusal no second attempt starts, the upkeep still merges, and status asks the operator."""
    events: list[tuple[str, dict[str, object]]] = []
    merges: list[int] = []
    refused = provider_refusal(NO_CREDIT)
    assert refused is not None
    loop = _loop(ProviderRefusedError(refused), events, merges)

    loop.run(max_cycles=3, sleep=lambda _s: None, interval_s=0)

    assert loop.delivered == ["1"]  # type: ignore[attr-defined]
    assert len(merges) == 3  # the loop still merges while paused
    paused = [p for kind, p in events if kind == "loop.paused"]
    assert [p["reason"] for p in paused] == ["no_credit"]
    assert paused[0]["error"] == NO_CREDIT
    trace = [{"event_type": kind, "payload": payload} for kind, payload in events]
    lines = refusal_lines(trace)
    assert lines[0] == f"the model provider refused (no_credit): {NO_CREDIT}"
    assert "dev-org start" in lines[1]


def test_a_refusal_with_a_reset_time_pauses_until_then_and_resumes() -> None:
    """A limit that names its reset holds every pick until that time, then resumes, both in the log."""
    events: list[tuple[str, dict[str, object]]] = []
    refused = provider_refusal(LIMIT, NOW)
    assert refused is not None
    assert refused.resets_at == NOW + timedelta(hours=3)
    loop = _loop(ProviderRefusedError(refused), events, [])
    clock = _Clock()
    loop.provider_pause = ProviderPause(now=clock)

    loop.run(max_cycles=2, sleep=lambda _s: None, interval_s=0)
    assert loop.delivered == ["1"]  # type: ignore[attr-defined]
    assert [p["resumes"] for kind, p in events if kind == "loop.paused"] == ["2026-12-28T15:00:00+00:00"]

    clock.at = NOW + timedelta(hours=3, seconds=1)
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)

    resumed = [p for kind, p in events if kind == "loop.resumed"]
    assert [p["by"] for p in resumed] == ["provider_reset"]
    assert loop.delivered == ["1", "2"]  # type: ignore[attr-defined]


def test_a_delivery_in_its_own_process_is_read_as_a_refusal_from_the_trace() -> None:
    """The loop's wiring turns a failed delivery whose trace names a refused key into the refusal."""
    with pytest.raises(ProviderRefusedError) as raised:
        raise_refusal(RuntimeError("the delivery exited with 1"), NO_KEY)
    assert raised.value.refusal.reason == "no_access"
    raise_refusal(RuntimeError("the delivery exited with 1"), "a rate limit, try later")  # not a refusal


def test_a_rate_limit_without_a_reset_time_is_no_refusal() -> None:
    """A plain rate limit is left to the engine's own retry, never a pause."""
    assert provider_refusal("rate limit reached") is None
    assert provider_refusal("usage limit reached, try again in 20 minutes", NOW) is not None
