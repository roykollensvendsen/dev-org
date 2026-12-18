"""The Stats tab's Why not picked chart and the panel that names the bottleneck (issue #1451)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from dev_org.commands import stats as stats_cmd
from dev_org.tui import stats_bottleneck, stats_series

if TYPE_CHECKING:
    import pathlib

NOW = datetime(2026, 12, 17, 14, 32, tzinfo=UTC)
START = stats_cmd.window_start(NOW, 24)


def at(minutes_ago: int) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def skipped(minutes_ago: int, issue: str, reason: str) -> dict[str, object]:
    return {
        "event_type": "loop.skipped",
        "occurred_at": at(minutes_ago),
        "task_id": "",
        "payload": {"external_id": issue, "reason": reason},
    }


RECORDED_SKIPS = [
    skipped(10, "GH-1", "3 deliveries at once already run"),
    skipped(11, "GH-1", "3 deliveries at once already run"),  # the same issue counts once
    skipped(12, "GH-2", "its files are held by #77"),
    skipped(13, "GH-3", "waits for #40, which is open"),
    skipped(14, "GH-4", "labelled needs:human"),
    skipped(15, "GH-5", "too big: split it first"),
    skipped(16, "GH-6", "no list of files to change"),
    skipped(17, "GH-7", "something nobody has named"),
    skipped(18, "GH-8", "not labelled ready"),  # no bottleneck
    skipped(19, "GH-9", "already has an open PR"),  # no bottleneck
]


def test_why_not_picked_counts_distinct_issues_by_kind() -> None:
    """Recorded ``loop.skipped`` reasons sort into the kinds, leaving out those that are no bottleneck."""
    doc = stats_cmd.stats_document(
        [], [], now=NOW, window="24h", recorded=stats_series.Recorded(RECORDED_SKIPS)
    )
    skips: Any = doc["skips"]
    got = {kind: sum(ys) for kind, ys in skips.items()}
    assert got == {
        "lanes full": 1,
        "files held by an open PR": 1,
        "waits for another issue": 1,
        "waits for the owner": 1,
        "too big": 1,
        "issue not ready": 1,
        "other": 1,
    }
    assert skips["lanes full"][-1] == 1


def test_skipped_events_are_read_from_the_trace(tmp_path: pathlib.Path) -> None:
    """The stats command keeps ``loop.skipped`` when it reads the trace, so the chart sees them."""
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(e) + "\n" for e in RECORDED_SKIPS))
    assert len(stats_cmd.read_events(trace, START)) == len(RECORDED_SKIPS)


DEFAULTS: dict[str, Any] = {
    "in_use": 3,
    "merged": 6,
    "failed": 0,
    "opened": 4,
    "engine_h": 0.5,
    "wait_h": 0.2,
    "skips": {},
}
HELD = "files held by an open PR"
DEPENDS = "waits for another issue"


def doc(**over: Any) -> dict[str, object]:
    """A stats document with the given numbers, otherwise a window with no bottleneck."""
    v = {**DEFAULTS, **over}
    summary: dict[str, object] = {"passes": 0, "stalled": 0, "top_reason": "checks are red"}
    if v["engine_h"] is not None:
        summary.update(engine_h=v["engine_h"], wait_h=v["wait_h"])
    return {
        "hours": 24,
        "merges": {"per_hour": [v["merged"]] + [0] * 23},
        "lanes": {"capacity": 3, "in_use": [v["in_use"]] * 10},
        "outcomes": {"PR opened": [v["opened"]], "draft or partial": [0], "failed": [v["failed"]]},
        "skips": {k: [n] for k, n in v["skips"].items()},
        "summary": summary,
    }


def bottleneck(text: str) -> str:
    return next(line for line in text.splitlines() if line.startswith("[b]Bottleneck"))


def test_panel_gives_the_window_numbers() -> None:
    text = stats_bottleneck.panel(doc())
    first = text.splitlines()[0]
    assert "6 merged (0.25/h)" in first
    assert "lanes in use 100% of 3" in first
    assert "deliveries failed 0%" in first
    assert "engine 30 min, opened→merged 12 min" in first


def test_free_lanes_name_the_commonest_skip_and_the_flow_tab() -> None:
    line = bottleneck(stats_bottleneck.panel(doc(in_use=0, skips={"issue not ready": 4, "too big": 1})))
    assert "Lanes stand free 100%" in line
    assert "issue not ready" in line
    assert "Look in Flow (Not picked)" in line


def test_free_lanes_with_nothing_waiting_point_to_the_board() -> None:
    assert "Look in Board" in bottleneck(stats_bottleneck.panel(doc(in_use=0)))


def test_slow_merging_names_the_merge_pass_reason() -> None:
    line = bottleneck(stats_bottleneck.panel(doc(engine_h=0.5, wait_h=3.0)))
    assert "PRs wait longer to merge (3.0 h)" in line
    assert "checks are red" in line
    assert "Look in Needs you and Flow" in line


def test_slow_engine_points_to_history() -> None:
    line = bottleneck(stats_bottleneck.panel(doc(engine_h=2.0, wait_h=0.1)))
    assert "The engine is the slow stage (2.0 h per delivery)" in line
    assert "Look in History" in line


def test_many_failures_lead_the_panel() -> None:
    line = bottleneck(stats_bottleneck.panel(doc(failed=9, opened=1, engine_h=1.0, wait_h=0.3)))
    assert "90% of deliveries fail" in line


def test_no_finding_says_so() -> None:
    assert "No bottleneck stands out" in stats_bottleneck.panel(doc(engine_h=None))


def test_dependency_waits_rank_below_held_files() -> None:
    """Free lanes caused only by dependencies come after a stall someone can act on (PR #1448)."""
    slow_engine = {"in_use": 1, "engine_h": 1.0, "wait_h": 0.6}
    held = stats_bottleneck.panel(doc(**slow_engine, skips={HELD: 3}))
    assert HELD in bottleneck(held)
    waits = stats_bottleneck.panel(doc(**slow_engine, skips={DEPENDS: 3}))
    assert "The engine is the slow stage" in bottleneck(waits)
    also = [line for line in waits.splitlines() if line.startswith("[dim]Also")]
    assert any(DEPENDS in line for line in also)


def test_an_actionable_kind_is_named_before_a_larger_dependency_count() -> None:
    text = stats_bottleneck.panel(doc(in_use=0, skips={DEPENDS: 9, HELD: 2}))
    assert HELD in bottleneck(text)
