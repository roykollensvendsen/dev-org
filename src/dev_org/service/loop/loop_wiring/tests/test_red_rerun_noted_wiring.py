"""The loop's own rerun paths note a red pull request's rerun where the stall watch reads it (issue #4418).

On 25 December the loop asked PR #4408's rerun at 19:37 UTC, and the watch
still called it red and not handed back at 19:50. The fix notes each rerun
through ``noting``; these tests replay that trace through the merge step's
first rerun and the loop's red-CI hand-back as the loop builds them, so a
path that drops ``noting`` brings the stall back.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.service.loop.loop_wiring import handback, merge_step

if TYPE_CHECKING:
    from collections.abc import Callable

    type Sink = Callable[[str, dict[str, object]], None]

_TRACE = (
    Path(__file__).resolve().parents[6]
    / "tests"
    / "fixtures"
    / "stalls"
    / "red_rerun_lagged_by_the_summary_check.jsonl"
)
_EVENTS: list[dict[str, Any]] = [json.loads(line) for line in _TRACE.read_text(encoding="utf-8").splitlines()]
_STALL = _EVENTS[-1]
_RERUN = _EVENTS[2]
_STALLED_AT = datetime.fromisoformat(_STALL["occurred_at"])
_RED_AT = _STALLED_AT - timedelta(seconds=_STALL["payload"]["age_seconds"])
_ASKED_AT = datetime.fromisoformat(_RERUN["occurred_at"])


def _merge_step_emit(on_event: Sink) -> Sink:
    """The trace the merge step's first rerun is built with, as the loop builds it."""
    merge_step.first_rerun_on(lambda: pytest.fail("the board is never read"), on_event)
    return _BUILT["emit"]


def _handback_emit(on_event: Sink) -> Sink:
    """The trace the loop's red-CI hand-back is built with, as the loop builds it."""
    handback.review_retry(
        lambda: pytest.fail("the board is never read"), on_event, lambda _red: None, Path("-")
    )
    return _BUILT["emit"]


_BUILT: dict[str, Sink] = {}


def _capturing(**kwargs: Any) -> object:
    """A stand-in for the red-CI step that keeps the trace it was given."""
    _BUILT["emit"] = kwargs["emit"]
    return object()


def _stalls(loop_emit: Sink | None) -> list[tuple[object, object]]:
    """Ask the rerun through ``loop_emit`` now, then watch PR #4408 every two minutes, shifted to now."""
    shift = datetime.fromtimestamp(time.time(), UTC) - _ASKED_AT
    if loop_emit is not None:
        loop_emit(_RERUN["event_type"], _RERUN["payload"])
    events: list[tuple[str, dict[str, object]]] = []
    snapshot = {
        "number": "4408",
        "checks": "FAILURE",
        "head_sha": _RERUN["payload"]["head_sha"],
        "branch": "devorg/4369-x",
    }
    now = _RED_AT + shift
    while now < _STALLED_AT + shift + timedelta(minutes=2):
        stall_watch.watch_pass([snapshot], "replayed", lambda name, p: events.append((name, p)), now)
        now += timedelta(minutes=2)
    return [(p["rule"], p["subject"]) for name, p in events if name == "flow.stalled"]


@pytest.mark.parametrize(("module", "built"), [(merge_step, _merge_step_emit), (handback, _handback_emit)])
def test_a_rerun_asked_by_the_loops_own_step_keeps_pr_4408_from_stalling(
    monkeypatch: pytest.MonkeyPatch, module: object, built: Callable[[Sink], Sink]
) -> None:
    """AC1 in the real flow: a rerun asked through the loop's own wiring relieves the rule for PR #4408."""
    monkeypatch.setattr(module, "CiHandback", _capturing)
    assert _stalls(built(lambda *_: None)) == []


def test_without_the_rerun_noted_the_stall_of_19_50_comes_back() -> None:
    """The replay can fail: with no rerun noted, the watch names PR #4408 again."""
    assert _stalls(None) == [("red-not-handed-back", "PR #4408")]
