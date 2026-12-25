"""The merge pass passes over a PR that blocks green ones behind it (issue #1636)."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from dev_org.agents import quality_python
from dev_org.core import merge_pass
from dev_org.core.stall import relief as stall_relief
from dev_org.core.stall import watch as stall_watch

T0 = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
BLOCKER = {"number": 1187, "checks": "SUCCESS", "mergeable": "CONFLICTING"}
GREEN = {"number": 1597, "checks": "SUCCESS", "mergeable": "MERGEABLE"}


def _queue(merged: list[int]):  # type: ignore[no-untyped-def]
    """A merge pass that spends itself on the first PR it may touch, as one at a time."""

    def run_once(snapshots):  # type: ignore[no-untyped-def]
        for snap in snapshots:
            if snap.get("needs_human"):
                continue
            if snap.get("mergeable") == "CONFLICTING":
                return SimpleNamespace(reason=f"PR #{snap['number']} is in conflict")
            merged.append(int(snap["number"]))
            return SimpleNamespace(reason=f"merged PR #{snap['number']}")
        return SimpleNamespace(reason="nothing to merge")

    return run_once


def _pass(
    snaps: list[dict[str, object]],
    minute: int,
    path: Path,
    events: list[tuple[str, dict[str, object]]],
    merged: list[int],
) -> None:
    """One pass at ``minute``: relief, the queue, then the watch on the queue's own order."""

    def record(event: str, payload: dict[str, object]) -> None:
        events.append((event, payload))

    ordered = stall_watch.relieved(snaps, record, path)
    _queue(merged)(ordered)
    stall_watch.tend(stall_watch.broken_rules(snaps), T0 + timedelta(minutes=minute), "r", record, path)


def _stalled(path: Path, events: list) -> None:  # type: ignore[type-arg]
    """Open the green-behind-blocker stall: seen at T0, broken past 15 minutes."""
    for minute in (0, 16):
        _pass([BLOCKER, GREEN], minute, path, events, [])


def test_a_green_pr_behind_a_conflicted_one_merges_on_the_next_pass(tmp_path: Path) -> None:
    path, events, merged = tmp_path / "s.json", [], []  # type: ignore[var-annotated]
    _stalled(path, events)
    assert merged == []
    _pass([BLOCKER, GREEN], 18, path, events, merged)
    assert merged == [1597]
    relieved = [p for e, p in events if e == "flow.relieved"]
    assert relieved == [{"rule": "green-behind-blocker", "blocker": "PR #1187", "passed_over": ["PR #1597"]}]


def test_the_blocker_regains_its_place_once_it_can_merge(tmp_path: Path) -> None:
    path, events = tmp_path / "s.json", []  # type: ignore[var-annotated]
    _stalled(path, events)
    snaps = [dict(BLOCKER), dict(GREEN)]
    stalls = [{"rule": stall_relief.RULE, "subject": "PR #1597", "blocked_by": "PR #1187", "stalled": True}]
    ordered, behind = stall_relief.relieve(snaps, stalls, ["PR #1187"])
    assert [s["number"] for s in ordered] == [1597, 1187]
    assert behind == {"PR #1187": ["PR #1597"]}
    assert snaps == [BLOCKER, GREEN]  # the PRs themselves are never changed
    fixed = {**BLOCKER, "mergeable": "MERGEABLE"}
    again = stall_watch.relieved([fixed, GREEN], lambda *_: None, path)
    assert [s["number"] for s in again] == [1187, 1597]
    assert not any(s.get("needs_human") for s in again)


def test_the_relief_writes_nothing_to_github(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Through the real hook: the relief calls no gateway operation at all."""
    path = tmp_path / "s.json"
    _stalled(path, [])
    monkeypatch.setattr("dev_org.core.stall_memory.STATE_PATH", path)
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    calls: list[str] = []

    class Gateway:
        def __getattr__(self, name: str):  # type: ignore[no-untyped-def]
            calls.append(name)
            raise AttributeError(name)

    merged: list[int] = []
    events: list[str] = []
    stall_watch.watched_pass([BLOCKER, GREEN], Gateway(), _queue(merged), lambda e, _p: events.append(e))
    assert merged == [1597]
    assert "flow.relieved" in events
    assert not [c for c in calls if c not in {"pr_files", "pr_file_changes"}]


def test_the_18_dec_queue_stall_is_relieved_within_15_minutes(tmp_path: Path) -> None:
    """Replay: PR #1187 conflicts ahead of green PR #1597, a pass every two minutes."""
    path, events, merged = tmp_path / "s.json", [], []  # type: ignore[var-annotated]
    merged_at = None
    for minute in range(0, 60, 2):
        queue = [BLOCKER] + ([GREEN] if not merged else [])
        _pass(queue, minute, path, events, merged)
        if merged and merged_at is None:
            merged_at = minute
    stalled_at = next(i for i, (e, _) in enumerate(events) if e == "flow.stalled")
    assert merged == [1597]
    assert merged_at is not None
    assert merged_at - 16 <= 15
    assert stalled_at < next(i for i, (e, _) in enumerate(events) if e == "flow.relieved")


def test_every_function_of_the_relief_stays_within_complexity_ten() -> None:
    """Each function is measured the way the quality report measures it."""
    tree = ast.parse(Path(stall_relief.__file__).read_text(encoding="utf-8"))
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]
    measured = {node.name: quality_python.complexity(node) for node in functions}
    assert "relieve" in measured
    assert {name: value for name, value in measured.items() if value > 10} == {}


def test_a_rule_with_no_relief_gets_none_and_is_journalled(caplog) -> None:  # type: ignore[no-untyped-def]
    """A stall whose rule has no entry in the table passes nothing over, and the journal names the rule."""
    snaps = [dict(BLOCKER), dict(GREEN)]
    stalls = [{"rule": "red-ready-pr", "subject": "PR #1597", "blocked_by": "PR #1187", "stalled": True}]
    assert "red-ready-pr" not in stall_relief.RELIEFS
    with caplog.at_level("INFO", logger=stall_relief.__name__):
        ordered, behind = stall_relief.relieve(snaps, stalls, ["PR #1187"])
    assert behind == {}
    assert ordered == snaps
    assert any("red-ready-pr" in r.getMessage() for r in caplog.records)
