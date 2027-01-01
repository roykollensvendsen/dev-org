"""A provider that refuses credit or the key stops the attempt and pauses the loop (DEL-R20, issue #5492).

The words that name such a refusal live in one small module, read by the
delivery, by the loop's credit watch and by its pause. These tests follow one
refusal through the real flow: the engine's error ends the attempt as stopped,
the loop starts nothing more but still merges, and ``dev-org status`` lists
the pause under NEEDS YOU with the command that resumes the loop.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from dev_org.core.board.loop.board_loop import BoardLoop, out_of_credit, provider_pause
from dev_org.core.delivery.failures.provider_refusal import (
    CREDIT_MARKERS,
    REFUSAL_REASONS,
    ProviderRefusedError,
    provider_refusal,
)
from dev_org.core.delivery.steps.delivery.tests.test_engine_error import FailingEngine, _runner, workspace
from dev_org.core.observe.views.views.needs import PROVIDER_REFUSALS
from dev_org.entries.commands import status as status_module
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue
from dev_org.model.contracts.adapter_contracts.engine import EngineError
from dev_org.model.results.attempt_count import counts_as_failure

if TYPE_CHECKING:
    import pathlib

__all__ = ["workspace"]

NO_CREDIT = "Error code: 402 - Your credit balance is too low to access the API"
NO_KEY = "Error code: 401 - invalid x-api-key"
NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)

type Events = list[tuple[str, dict[str, object]]]


def _issue(number: int) -> BoardIssue:
    return BoardIssue(external_id=str(number), title=f"Issue {number}", body="", labels=frozenset({"ready"}))


def _refused_loop(events: Events, merges: list[int], delivered: list[str]) -> BoardLoop:
    """A loop over two ready issues whose every delivery the provider refuses for a key."""
    refusal = provider_refusal(NO_KEY)
    assert refusal is not None

    def deliver(issue: BoardIssue) -> object:
        delivered.append(issue.external_id)
        raise ProviderRefusedError(refusal)

    return BoardLoop(
        fetch=lambda: [_issue(1), _issue(2)],
        deliver=deliver,
        select_fn=lambda candidates, *_args, **_kwargs: candidates[0] if candidates else None,
        max_concurrent=1,
        on_event=lambda kind, payload: events.append((kind, payload)),
        merge_pass=lambda: merges.append(1),
    )


@pytest.mark.parametrize(("words", "reason"), [(NO_CREDIT, "no_credit"), (NO_KEY, "no_access")])
def test_an_engine_refusal_ends_the_attempt_stopped_with_its_reason(
    workspace: pathlib.Path, words: str, reason: str
) -> None:
    """An engine error naming no credit or a refused key ends as stopped, its reason in the record."""
    events: list[dict[str, object]] = []
    runner = _runner(workspace, FailingEngine(EngineError(words)), events.append)

    with pytest.raises(ProviderRefusedError) as ended:
        runner.deliver(external_id="GH-91")

    assert ended.value.refusal.reason == reason
    (end,) = [e for e in events if e.get("event_type") == "delivery.ended"]
    payload = end["payload"]
    assert isinstance(payload, dict)
    assert payload["outcome"] == "stopped"
    assert f"({reason})" in str(payload["reason"])
    assert words in str(payload["reason"])
    assert not counts_as_failure(str(payload["reason"]))


def test_a_refusal_pauses_the_loop_which_starts_nothing_and_still_merges() -> None:
    """After one refused key the loop pauses once, starts no second attempt, and merges every look."""
    events: Events = []
    merges: list[int] = []
    delivered: list[str] = []
    loop = _refused_loop(events, merges, delivered)

    loop.run(max_cycles=4, sleep=lambda _s: None, interval_s=0)

    assert delivered == ["1"]
    assert len(merges) == 4
    paused = [payload for kind, payload in events if kind == "loop.paused"]
    assert [p["reason"] for p in paused] == ["no_access"]
    assert paused[0]["resumes"] is None


def test_status_lists_the_pause_under_needs_you_with_the_resume_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The status view, read from the loop's own trace, names the refusal and ``dev-org start``."""
    events: Events = []
    _refused_loop(events, [], []).run(max_cycles=2, sleep=lambda _s: None, interval_s=0)
    trace: list[dict[str, object]] = [{"event_type": kind, "payload": payload} for kind, payload in events]
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_board", lambda _repo: [])
    monkeypatch.setattr(status_module, "_store", InMemoryStore)

    lines = status_module.overview_lines(status_module.read_overview(trace))

    needs_at = next(i for i, line in enumerate(lines) if line.startswith("NEEDS YOU"))
    assert lines[needs_at] == "NEEDS YOU 1"
    after = "\n".join(lines[needs_at:])
    assert f"the model provider refused (no_access): {NO_KEY}" in after
    assert "dev-org start" in after


def test_the_loop_and_the_status_view_agree_with_the_refusal_words() -> None:
    """The credit watch, the loop's pause and the status view keep the refusal's words and reasons.

    They hold their own copies, because an import from the loop into the
    refusal module would make the loop lean on a less stable part.
    """
    assert CREDIT_MARKERS == out_of_credit.CREDIT_MARKERS
    assert not out_of_credit.says_out_of_credit(NO_KEY)
    assert frozenset({"model_unknown", "no_credit", "no_access", "limit_reached"}) == REFUSAL_REASONS
    assert PROVIDER_REFUSALS == REFUSAL_REASONS
    assert provider_pause.REFUSAL_REASONS == REFUSAL_REASONS
