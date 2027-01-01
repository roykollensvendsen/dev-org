"""One unknown model, followed from the engine to the whole status page (DEL-R53, issue #5799).

Neighbouring tests check the parts: the words, the pause and its two status
lines. These follow one failure from a real delivery runner through the
loop's pause to the page ``dev-org status`` prints.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.steps.delivery.tests.test_engine_error import FailingEngine, _runner, workspace
from dev_org.entries.commands import status as status_module
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue
from dev_org.model.contracts.adapter_contracts.engine import ModelUnknownError

if TYPE_CHECKING:
    import pathlib

    import pytest

__all__ = ["workspace"]

WORDS = "the provider does not know the model 'ergo-1.0': model 'ergo-1.0' not found"
NOW = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)

type Events = list[tuple[str, dict[str, object]]]


def _paused_run(workspace: pathlib.Path) -> tuple[list[str], list[int], Events]:
    """Four looks over two ready issues, each delivered by a real runner whose model is unknown."""
    delivered: list[str] = []
    merges: list[int] = []
    events: Events = []

    def deliver(issue: BoardIssue) -> object:
        delivered.append(issue.external_id)
        runner = _runner(workspace, FailingEngine(ModelUnknownError(WORDS)), lambda _event: None)
        return runner.deliver(external_id=issue.external_id)

    loop = BoardLoop(
        fetch=lambda: [
            BoardIssue(external_id=number, title=number, body="", labels=frozenset({"ready"}))
            for number in ("GH-1", "GH-2")
        ],
        deliver=deliver,
        select_fn=lambda candidates, *_args, **_kwargs: candidates[0] if candidates else None,
        max_concurrent=1,
        merge_pass=lambda: merges.append(len(delivered)),
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    loop.run(max_cycles=4, sleep=lambda _s: None, interval_s=0)
    return delivered, merges, events


def test_the_loop_pauses_on_an_unknown_model_and_still_merges(workspace: pathlib.Path) -> None:
    """The second ready issue is never tried, and merge passes run after the pause."""
    delivered, merges, events = _paused_run(workspace)

    assert delivered == ["GH-1"]
    assert [payload["reason"] for kind, payload in events if kind == "loop.paused"] == ["model_unknown"]
    assert merges.count(1) >= 3


def test_the_status_page_lists_the_unknown_model_under_needs_you(
    workspace: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The whole page counts the pause under NEEDS YOU, with the model and the resume command."""
    _delivered, _merges, events = _paused_run(workspace)
    trace: list[dict[str, object]] = [{"event_type": kind, "payload": payload} for kind, payload in events]
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_board", lambda _repo: [])
    monkeypatch.setattr(status_module, "_store", InMemoryStore)

    lines = status_module.overview_lines(status_module.read_overview(trace))

    needs = "\n".join(lines[lines.index("NEEDS YOU 1") :])
    assert "(model_unknown)" in needs
    assert "'ergo-1.0'" in needs
    assert "dev-org start" in needs
