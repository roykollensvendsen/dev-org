"""A held red pull request whose rerun was asked before a restart is looked at again (issue #4244).

On 25 December the sweep asked PR #4212's rerun at 12:47 UTC. The rerun
failed at 12:48, the loop restarted at 12:52 and forgot it had asked, and
the watch named the PR red and not handed back at 13:09.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core.merge.ci.red_pr_sweep import FAILED_AGAIN, RedPrSweep, noting
from dev_org.core.merge.drafts.ready_on_ci_round import WAITING
from dev_org.core.observe.watch.stall import watch as stall_watch

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

_TRACE = (
    (Path(__file__).resolve().parents[7] / "tests") / "fixtures" / "stalls" / "red_waits_for_its_rerun.jsonl"
)
_EVENTS: list[dict[str, Any]] = [json.loads(line) for line in _TRACE.read_text(encoding="utf-8").splitlines()]
_STALL = _EVENTS[-1]
_STALLED_AT = datetime.fromisoformat(_STALL["occurred_at"])
_RED_AT = _STALLED_AT - timedelta(seconds=_STALL["payload"]["age_seconds"])
_RESTART_AT = datetime.fromisoformat("2026-12-25T12:52:38+00:00")
_HEAD = str(_EVENTS[3]["payload"]["head_sha"])


def _restarted_sweep(emit: Callable[[str, dict[str, object]], None]) -> RedPrSweep:
    """The restarted loop's sweep: PR #4212 red and held, its head already rerun, no stall to look at."""
    WAITING.hold_for_handback("4198", "4212")
    return RedPrSweep(lambda: [("4198", "4212")], emit, WAITING, rerun=lambda _issue: False)


def _stalls() -> list[tuple[object, object]]:
    """The loop's trace through ``noting`` at its own times, the restart, and the watch on PR #4212."""
    events: list[tuple[str, dict[str, object]]] = []

    def emit(name: str, payload: dict[str, object]) -> None:
        events.append((name, payload))

    loop_emit, sweep = noting(emit), None
    pending = list(_EVENTS[:-1])
    snapshot = {"number": "4212", "checks": "FAILURE", "head_sha": _HEAD, "branch": "devorg/4198-journal"}
    now = _RED_AT
    while now < _STALLED_AT + timedelta(minutes=2):
        while pending and datetime.fromisoformat(pending[0]["occurred_at"]) <= now:
            event = pending.pop(0)
            loop_emit(event["event_type"], event["payload"])
        if sweep is None and now >= _RESTART_AT:
            sweep = _restarted_sweep(emit)
        if sweep is not None:
            sweep()
        stall_watch.watch_pass([snapshot], "replayed", emit, now)
        now += timedelta(minutes=2)
    return [(p["rule"], p["subject"]) for name, p in events if name == "flow.stalled"]


def test_the_replayed_trace_no_longer_stalls_pr_4212_after_the_restart() -> None:
    """AC1: the restarted sweep finds the rerun noted, notes it failed again, and the rule holds."""
    assert (_STALL["payload"]["rule"], _STALL["payload"]["subject"]) == ("red-not-handed-back", "PR #4212")
    assert _stalls() == []
    assert WAITING.red_note("4212") == FAILED_AGAIN


def test_without_the_noted_rerun_the_stall_of_13_09_comes_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """The replay can fail: forget the noted rerun on restart and the recorded stall returns."""

    def memory_only(self: RedPrSweep, issue: str, pr: str, stalled: frozenset[str]) -> None:
        if pr in stalled or self._asked.pop(pr, None) is not None:  # the look of issue #3975
            self._note(pr, asked=self._ask_rerun(issue, pr), otherwise=FAILED_AGAIN)

    monkeypatch.setattr(RedPrSweep, "_red_again", memory_only)
    assert _stalls() == [("red-not-handed-back", "PR #4212")]
