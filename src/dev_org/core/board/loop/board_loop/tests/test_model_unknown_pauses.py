"""After an unknown model the paused loop still merges, and status names the fix (DEL-R53, issue #5763).

Issue #5647 made such an attempt end as stopped and pause the loop. These
tests prove the rest of the rule: the pause holds only the pick, so the
merge pass runs on, and NEEDS YOU names the model and the settings line.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.board_loop.out_of_credit import CreditWatch
from dev_org.core.board.loop.board_loop.provider_pause import MODEL_LINE, model_asks, refused_model
from dev_org.core.delivery.failures.provider_refusal import ProviderRefusedError
from dev_org.core.delivery.steps.delivery.tests.test_engine_error import FailingEngine, _runner, workspace
from dev_org.core.observe.views.views.needs import refusal_lines
from dev_org.entries.commands.work.credit_wiring import EngineErrors, watching
from dev_org.model.board.board import BoardIssue
from dev_org.model.contracts.adapter_contracts.engine import ModelUnknownError

if TYPE_CHECKING:
    import pathlib

__all__ = ["workspace"]

WORDS = "the provider does not know the model 'ergo-1.0': model 'ergo-1.0' not found"


def _issue(number: int) -> BoardIssue:
    return BoardIssue(external_id=str(number), title=f"Issue {number}", body="", labels=frozenset({"ready"}))


def _attempt_trace(workspace: pathlib.Path) -> list[dict[str, object]]:
    """The trace of one delivery whose scripted engine does not know the model."""
    events: list[dict[str, object]] = []
    runner = _runner(workspace, FailingEngine(ModelUnknownError(WORDS)), events.append)
    with pytest.raises(ProviderRefusedError):
        runner.deliver(external_id="GH-1")
    return events


def _paused_loop_run(
    workspace: pathlib.Path, tmp_path: pathlib.Path
) -> tuple[list[str], list[int], list[tuple[str, dict[str, object]]]]:
    """Run four looks after an unknown model: what was delivered, the merge passes, the events."""
    attempt_events = _attempt_trace(workspace)
    trace = tmp_path / "follow.jsonl"
    trace.touch()
    errors = EngineErrors(trace)
    errors.start_at_end()
    delivered: list[str] = []
    merges: list[int] = []
    events: list[tuple[str, dict[str, object]]] = []

    def deliver(issue: BoardIssue) -> object:
        delivered.append(issue.external_id)
        trace.write_text("".join(f"{json.dumps(e, default=str)}\n" for e in attempt_events), encoding="utf-8")
        failure = "the delivery exited with 1"
        raise RuntimeError(failure)

    loop = BoardLoop(
        fetch=lambda: [_issue(1), _issue(2), _issue(3)],
        deliver=watching(
            deliver, CreditWatch(lambda _kind, _payload: None), errors, lambda _issue: "opencode"
        ),
        select_fn=lambda candidates, *_args, **_kwargs: candidates[0] if candidates else None,
        max_concurrent=1,
        merge_pass=lambda: merges.append(len(merges)),
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    loop.run(max_cycles=4, sleep=lambda _s: None, interval_s=0)
    return delivered, merges, events


def test_the_paused_loop_starts_no_attempt_but_still_merges(
    workspace: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """After the unknown model only the first issue is tried, and every look still runs its merge pass."""
    delivered, merges, events = _paused_loop_run(workspace, tmp_path)

    assert delivered == ["1"]
    assert [kind for kind, _payload in events].count("loop.paused") == 1
    assert len(merges) >= 4


def test_status_names_the_model_and_the_settings_line(
    workspace: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """The NEEDS YOU lines of the pause name the unknown model and the line in the settings to change."""
    _delivered, _merges, events = _paused_loop_run(workspace, tmp_path)
    (paused,) = [payload for kind, payload in events if kind == "loop.paused"]

    lines = refusal_lines([{"event_type": kind, "payload": payload} for kind, payload in events])

    assert paused["model"] == "ergo-1.0"
    assert "(model_unknown)" in lines[0]
    assert "'ergo-1.0'" in lines[1]
    assert MODEL_LINE in lines[1]
    assert lines[1].endswith("dev-org start")


def test_words_that_name_no_model_still_name_the_settings_line() -> None:
    """A provider's words without the model's name still tell the operator where to change it."""
    assert refused_model("no such model") is None
    assert model_asks("no such model").startswith(f"name a model it knows on {MODEL_LINE}")
