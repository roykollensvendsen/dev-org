"""The stall watch names a stuck PR or issue within minutes (issue #1606)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING

from dev_org.commands import needs
from dev_org.core import merge_pass, stall_watch

if TYPE_CHECKING:
    from pathlib import Path

T0 = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)


def _replay(
    passes: list[tuple[int, list[dict[str, object]]]], path: Path, **kw: object
) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for minute, snaps in passes:
        broken = stall_watch.broken_rules(snaps, **kw)  # type: ignore[arg-type]
        stall_watch.tend(
            broken,
            T0 + timedelta(minutes=minute),
            "PR #1187 is merging",
            lambda e, p: events.append((e, p)),
            path,
        )
    return events


def test_green_pr_behind_another_stalls_once_then_unstalls(tmp_path: Path) -> None:
    """Trace of PR #1597 waiting green behind PR #1187: one stall, one recovery."""
    green = {"number": 1597, "checks": "SUCCESS", "mergeable": "MERGEABLE"}
    armed = {"number": 1187, "checks": "SUCCESS", "auto_merge_armed": True}
    passes = [(m, [armed, green]) for m in range(0, 30, 2)] + [
        (30, [armed, {**green, "auto_merge_armed": True}])
    ]
    events = _replay(passes, tmp_path / "s.json")
    assert [e for e, _ in events] == ["flow.stalled", "flow.unstalled"]
    payload = events[0][1]
    assert payload["rule"] == stall_watch.GREEN_NOT_ARMED
    assert payload["subject"] == "PR #1597"
    assert payload["age_seconds"] == 600
    assert payload["reason"] == "PR #1187 is merging"


def test_red_ready_pr_stalls_after_twenty_minutes(tmp_path: Path) -> None:
    """Trace of PR #1573, red and ready, never handed back: one event."""
    red = {"number": 1573, "checks": "FAILURE"}
    events = _replay([(m, [red]) for m in range(0, 40, 5)], tmp_path / "s.json")
    assert [(e, p["rule"], p["age_seconds"]) for e, p in events] == [
        ("flow.stalled", "red-not-handed-back", 1200)
    ]


def test_held_draft_or_conflicting_prs_are_not_stalls() -> None:
    snaps = [
        {"number": 1, "checks": "SUCCESS", "needs_human": True},
        {"number": 2, "checks": "FAILURE", "draft": True},
        {"number": 3, "checks": "SUCCESS", "mergeable": "CONFLICTING"},
    ]
    assert stall_watch.broken_rules(snaps) == []


def test_lane_on_closed_issue_and_repeated_skip(tmp_path: Path) -> None:
    lanes = [{"issue": 1500, "state": "running", "issue_state": "closed"}]
    events = _replay([(0, [])], tmp_path / "s.json", lanes=lanes, skips={"issue #1400": 11, "issue #1401": 3})
    assert sorted(p["rule"] for _, p in events) == ["lane-on-closed-issue", "skipped-again"]


def test_loop_skips_counted_reach_the_merge_pass(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Eleven skips in a row for one reason stall the issue on the next merge pass; a new reason resets."""
    monkeypatch.setattr(stall_watch, "STATE_PATH", tmp_path / "s.json")
    passed: list[str] = []
    sink = stall_watch.counting_skips(lambda e, _p: passed.append(e))
    for _ in range(11):
        sink("loop.skipped", {"external_id": "1400", "reason": "it already has an open PR"})
    sink("loop.skipped", {"external_id": "1401", "reason": "blocked"})
    sink("loop.skipped", {"external_id": "1401", "reason": "held"})
    assert passed.count("loop.skipped") == 13
    assert stall_watch.skip_counts() == {"issue #1400": 11, "issue #1401": 1}
    events: list[tuple[str, dict]] = []
    stall_watch.watch_pass([], "nothing to merge", lambda e, p: events.append((e, p)), T0)
    assert [(e, p["rule"], p["subject"]) for e, p in events] == [
        ("flow.stalled", "skipped-again", "issue #1400")
    ]


def test_merge_pass_runs_the_watch(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The real merge pass hook calls the watch with the pass's snapshots."""
    monkeypatch.setattr(stall_watch, "STATE_PATH", tmp_path / "s.json")
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    events: list[str] = []
    service = SimpleNamespace(
        run_once=lambda _s: SimpleNamespace(reason="nothing to merge"),
        on_event=lambda e, _p: events.append(e),
    )
    reason = stall_watch.watched_pass(
        [{"number": 9, "checks": "FAILURE"}], object(), service.run_once, service.on_event
    )
    assert reason.startswith("nothing to merge")
    assert (tmp_path / "s.json").exists()


def test_merge_pass_without_event_sink_still_watches(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A merge service with no event sink keeps the stall memory and does not fail."""
    monkeypatch.setattr(stall_watch, "STATE_PATH", tmp_path / "s.json")
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    service = SimpleNamespace(run_once=lambda _s: SimpleNamespace(reason="nothing to merge"))
    reason = stall_watch.watched_pass([{"number": 9, "checks": "FAILURE"}], object(), service.run_once, None)
    assert reason.startswith("nothing to merge")
    assert (tmp_path / "s.json").exists()


def test_needs_lists_open_stalls(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "s.json"
    stall_watch.tend([stall_watch.Broken("red-not-handed-back", "PR #1573")], T0, "r", lambda *_: None, path)
    stall_watch.tend(
        [stall_watch.Broken("red-not-handed-back", "PR #1573")],
        T0 + timedelta(minutes=25),
        "r",
        lambda *_: None,
        path,
    )
    monkeypatch.setattr(stall_watch, "STATE_PATH", path)
    lines = needs.stall_lines(stall_watch.open_stalls(T0 + timedelta(minutes=30)))
    assert lines == ["STALLED 1", "PR #1573  red-not-handed-back, stalled 30m"]
