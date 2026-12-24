"""A red pull request whose checks are running again is not named as a red ready PR (issue #3700).

On 24 December PR #3657's head was red at 09.05 UTC. Its failed shards were rerun at
09.53, but the summary check ``checks (3.14)`` still showed the old failure. At 09.54
the rule ``red-ready-pr`` named the PR as stalled, while its checks were running.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from dev_org.core.stall import watch as stall_watch

_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_ready_rerunning.jsonl"
_CHECK = "checks (3.14)"


def _stall() -> dict[str, object]:
    """The trace's one stall record."""
    events = [json.loads(line) for line in _TRACE.read_text(encoding="utf-8").splitlines()]
    return next(event for event in events if event["event_type"] == "flow.stalled")


def _snapshot(first: str, fourth: str, *extra: dict[str, object]) -> dict[str, object]:
    """PR #3657 with the summary check failed and its two failed shards in the given status."""
    summary = {"name": _CHECK, "status": "COMPLETED", "conclusion": "FAILURE"}
    shards = [{"name": "checks (3.14, 1)", "status": first}, {"name": "checks (3.14, 4)", "status": fourth}]
    return {"number": 3657, "head_sha": "41183d99", "check_runs": [*shards, summary, *extra]}


def _replay(at_stall: dict[str, object], state: Path) -> list[str]:
    """The subjects named stalled when the PR is red, then as the trace's last pass saw it."""
    stall = _stall()
    stalled_at = datetime.fromisoformat(str(stall["occurred_at"]))
    red_since = stalled_at - timedelta(seconds=int(stall["payload"]["age_seconds"]))  # type: ignore[index]
    red = _snapshot("COMPLETED", "COMPLETED")
    named: list[str] = []

    def record(event: str, payload: dict[str, object]) -> None:
        if event == "flow.stalled":
            named.append(str(payload["subject"]))

    for now, snap in ((red_since, red), (red_since + timedelta(minutes=15), red), (stalled_at, at_stall)):
        stall_watch.tend(stall_watch.red_ready_prs([snap]), now, "pass", record, state)
    return named


def test_trace_3700_pr_3657_rerunning_its_checks_is_not_named_red_ready(tmp_path: Path) -> None:
    """Replay: the shards run again at the stall's pass, so PR #3657 is not named."""
    stall = _stall()
    assert stall["payload"]["rule"] == "red-ready-pr"  # type: ignore[index]
    assert stall["payload"]["check"] == _CHECK  # type: ignore[index]
    assert _replay(_snapshot("IN_PROGRESS", "QUEUED"), tmp_path / "stalls.json") == []


def test_a_pr_still_red_with_nothing_running_is_named(tmp_path: Path) -> None:
    """The same PR, red with every check finished, is still named after 30 minutes."""
    assert _replay(_snapshot("COMPLETED", "COMPLETED"), tmp_path / "stalls.json") == ["PR #3657"]


def test_an_optional_check_still_running_does_not_hide_the_red(tmp_path: Path) -> None:
    """A check marked optional that has not finished leaves a red PR named."""
    snap = _snapshot("COMPLETED", "COMPLETED", {"name": "slow", "status": "IN_PROGRESS", "required": False})
    assert _replay(snap, tmp_path / "stalls.json") == ["PR #3657"]
