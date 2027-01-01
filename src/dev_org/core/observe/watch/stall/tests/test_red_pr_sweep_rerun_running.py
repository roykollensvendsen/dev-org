"""A red pull request whose head's rerun is still running is not called un-handed-back (issue #4418).

On 25 December PR #4408 turned red at 19:25 UTC. The sweep held it at 19:37
and asked the head's one rerun at 19:37:33. While that rerun ran, the
required summary check `checks (3.14)` still read failed, and the watch
called the PR red and not handed back at 19:50.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core.merge.ci import red_pr_sweep
from dev_org.core.merge.ci.red_pr_sweep import WAITING_RERUN, noting
from dev_org.core.merge.drafts.ready_on_ci_round import WAITING, WaitingDrafts
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.core.observe.watch.stall_memory import RED_NOT_HANDED_BACK

if TYPE_CHECKING:
    import pytest

_TRACE = (
    (Path(__file__).resolve().parents[7] / "tests")
    / "fixtures"
    / "stalls"
    / "red_rerun_lagged_by_the_summary_check.jsonl"
)
_EVENTS: list[dict[str, Any]] = [json.loads(line) for line in _TRACE.read_text(encoding="utf-8").splitlines()]
_STALL = _EVENTS[-1]
_STALLED_AT = datetime.fromisoformat(_STALL["occurred_at"])
_RED_AT = _STALLED_AT - timedelta(seconds=_STALL["payload"]["age_seconds"])
_HEAD = str(_EVENTS[2]["payload"]["head_sha"])


_UNTIL = _STALLED_AT + timedelta(minutes=2)


def _stalls(head: str = _HEAD, until: datetime = _UNTIL) -> list[tuple[object, object]]:
    """The loop's trace through ``noting`` at its own times, and the watch on PR #4408 every two minutes."""
    events: list[tuple[str, dict[str, object]]] = []

    def emit(name: str, payload: dict[str, object]) -> None:
        events.append((name, payload))

    now = _RED_AT

    def clock() -> float:
        return now.timestamp()

    loop_emit = noting(emit, clock=clock)
    pending = list(_EVENTS[:-1])
    snapshot = {"number": "4408", "checks": "FAILURE", "head_sha": head, "branch": "devorg/4369-x"}
    while now < until:
        while pending and datetime.fromisoformat(pending[0]["occurred_at"]) <= now:
            event = pending.pop(0)
            loop_emit(event["event_type"], event["payload"])
        stall_watch.watch_pass([snapshot], "replayed", emit, now)
        now += timedelta(minutes=2)
    return [(p["rule"], p["subject"]) for name, p in events if name == "flow.stalled"]


def test_the_replayed_trace_no_longer_stalls_pr_4408_while_its_rerun_runs() -> None:
    """AC1: the rerun asked on PR #4408's head counts as its hand-back under way, so the rule holds."""
    assert (_STALL["payload"]["rule"], _STALL["payload"]["subject"]) == ("red-not-handed-back", "PR #4408")
    assert _stalls() == []
    assert WAITING.red_note("4408") == WAITING_RERUN


def test_a_rerun_asked_on_another_head_still_stalls_pr_4408() -> None:
    """A new red head has had no rerun yet, so the rule still names it."""
    assert _stalls(head="a-newer-head") == [("red-not-handed-back", "PR #4408")]


def test_a_rerun_that_outlasts_a_run_stalls_pr_4408_again() -> None:
    """A rerun asked longer ago than a CI run lasts no longer covers the red head; the rule counts on."""
    asked = datetime.fromisoformat(_EVENTS[2]["occurred_at"])
    limit = stall_watch.LIMITS[RED_NOT_HANDED_BACK]
    until = asked + timedelta(seconds=red_pr_sweep.RERUN_RUNS_S, minutes=2) + limit
    assert _stalls(until=until) == [("red-not-handed-back", "PR #4408")]


def test_without_the_running_rerun_the_stall_of_19_50_comes_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """The replay can fail: ignore the running rerun and the recorded stall returns."""
    monkeypatch.setattr(red_pr_sweep, "rerun_running", lambda *_args, **_kw: False)
    assert _stalls() == [("red-not-handed-back", "PR #4408")]


def test_a_restarted_loop_still_sees_the_rerun_asked_before_it_stopped(tmp_path: Path) -> None:
    """The rerun's head and moment are kept on disk, so a fresh register on the same file reads them."""
    asked = datetime.fromisoformat(_EVENTS[2]["occurred_at"]).timestamp()
    path = tmp_path / "waiting.json"
    loop_emit = noting(lambda *_: None, WaitingDrafts(path), clock=lambda: asked)
    loop_emit(_EVENTS[2]["event_type"], _EVENTS[2]["payload"])
    assert red_pr_sweep.rerun_running("4408", _HEAD, asked + 60, WaitingDrafts(path))
