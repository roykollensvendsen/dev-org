"""Replay issue #1604's stall through the merge pass's stall watch (issue #4925, epic #1605).

On 18 Dec PR #1187 sat in conflict at the head of the merge queue, and green
PR #1597 waited behind it for more than 15 minutes with nothing naming the
hold. The fixture holds the merge passes of that morning, one per line: the
pass's time and the PR snapshots it read. The replay drives the real
``watched_pass`` hook with a fake merge step that only notes the order it is
given, a board in memory, and no ``gh`` or ``git`` (DEL-R38).
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core.merge.gate import merge_pass
from dev_org.core.observe.watch import stall_memory
from dev_org.core.observe.watch.stall import lesson as stall_lesson
from dev_org.core.observe.watch.stall import relief as stall_relief
from dev_org.core.observe.watch.stall import watch as stall_watch

if TYPE_CHECKING:
    import pytest

TRACE = (Path(__file__).resolve().parents[7] / "tests") / "fixtures" / "stall" / "conflict-head-1604.jsonl"
Event = tuple[datetime, str, dict[str, object]]


@dataclass(frozen=True)
class _Outcome:
    """What one merge pass answers; the hook reads only its reason."""

    reason: str


@dataclass
class _Pass:
    """One replayed merge pass: its time and the order the merge step was given."""

    at: datetime
    order: list[dict[str, object]] = field(default_factory=list)


class _Board:
    """The lesson step's only way out, kept in memory so nothing reaches GitHub."""

    def __init__(self) -> None:
        self.created: list[dict[str, object]] = []

    def open_issues_labelled(self, _label: str) -> list[dict[str, object]]:
        return []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        self.created.append({"title": title, "body": body, "labels": labels, "milestone": milestone})
        return str(9000 + len(self.created))

    def add_issue_comment(self, _external_id: str, _body: str) -> None:
        return None


def _rows() -> list[dict[str, Any]]:
    lines = TRACE.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _no_process(*args: object, **_kwargs: object) -> None:
    """Fail the test: the replay must not start gh, git or any other process."""
    started = repr(args)
    assert not started, f"the replay started a process: {started}"


def _isolate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the replay's memory in a test folder and refuse every subprocess."""
    memory = tmp_path / "stalls.json"
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", memory)
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", memory.with_name("likeness.json"))
    monkeypatch.setattr(stall_lesson, "trace_path", lambda: TRACE)
    for name in ("run", "Popen", "check_output", "check_call", "call"):
        monkeypatch.setattr(subprocess, name, _no_process)


def _replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[list[Event], list[_Pass]]:
    """Every event the watched pass records, and the order each pass's merge step was given."""
    _isolate(tmp_path, monkeypatch)
    events: list[Event] = []
    passes: list[_Pass] = []
    for row in _rows():
        one = _Pass(datetime.fromisoformat(str(row["at"])))
        passes.append(one)

        def run_once(order: Any, seen: _Pass = one) -> _Outcome:
            seen.order = [dict(snap) for snap in order]
            return _Outcome("no mergeable PR; passed over #1187 (merge conflict with main)")

        def record(event: str, payload: dict[str, object], at: datetime = one.at) -> None:
            events.append((at, event, payload))

        live = stall_watch.LiveFacts(now=one.at)
        stall_watch.watched_pass(row["snapshots"], _Board(), run_once, record, live)
    return events, passes


def _named(events: list[Event], name: str) -> list[Event]:
    return [one for one in events if one[1] == name]


def _turned_green() -> datetime:
    """The first pass where PR #1597's checks read green."""
    greens = [row["at"] for row in _rows() if _green(row)]
    assert greens, "PR #1597 never turns green in the trace"
    return datetime.fromisoformat(str(greens[0]))


def _green(row: dict[str, Any]) -> bool:
    """Whether PR #1597's checks read green in this pass."""
    return any(s["number"] == 1597 and s["checks"] == "SUCCESS" for s in row["snapshots"])


def _first_tried(order: list[dict[str, object]]) -> int:
    """The PR the merge step tries first: the first one not held back."""
    free = [snap for snap in order if not snap.get("relief_hold") and not snap.get("needs_human")]
    return int(str(free[0]["number"]))


def test_replay_names_the_conflict_at_the_head_within_fifteen_minutes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One flow.stalled names the rule, PR #1187 as the blocker and PR #1597 as the PR held."""
    events, _ = _replay(tmp_path, monkeypatch)
    stalled = _named(events, "flow.stalled")
    assert len(stalled) == 1, stalled
    at, _, payload = stalled[0]
    assert payload["rule"] == stall_memory.GREEN_BEHIND_BLOCKER
    assert payload["blocked_by"] == "PR #1187"
    assert payload["subject"] == "PR #1597"
    assert at - _turned_green() <= timedelta(minutes=15)


def test_replay_passes_over_the_conflicted_pr_so_the_green_one_is_tried_next(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After the stall the pass holds PR #1187 back once, and PR #1597 is the next merge it tries."""
    events, passes = _replay(tmp_path, monkeypatch)
    stalled_at = _named(events, "flow.stalled")[0][0]
    relieved = _named(events, "flow.relieved")
    assert [payload for _, _, payload in relieved] == [
        {"rule": stall_relief.RULE, "blocker": "PR #1187", "passed_over": ["PR #1597"]}
    ]
    after = [one for one in passes if one.at > stalled_at]
    assert after, "the trace must hold a pass after the stall is named"
    assert after[0].at == relieved[0][0]
    for one in after:
        assert _first_tried(one.order) == 1597
        assert one.order[-1]["number"] == 1187
        assert one.order[-1]["relief_hold"] is True


def test_replay_keeps_the_queue_order_until_the_stall_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before the stall nothing is passed over: PR #1187 keeps its place at the head."""
    events, passes = _replay(tmp_path, monkeypatch)
    stalled_at = _named(events, "flow.stalled")[0][0]
    before = [one for one in passes if one.at <= stalled_at]
    assert before
    assert all(one.order[0]["number"] == 1187 and not one.order[0].get("relief_hold") for one in before)
