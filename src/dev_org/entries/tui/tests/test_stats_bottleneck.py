"""The Stats tab's Why not picked chart and the panel that names the bottleneck (issue #1451)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from rich.console import Console

from dev_org.entries.commands import stats as stats_cmd
from dev_org.entries.commands.stats import stats_bottleneck, stats_series
from dev_org.entries.tui import stats_box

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


def bottleneck(d: dict[str, object]) -> str:
    """The finding that leads the box, or an empty string when there is none."""
    return next(iter(stats_bottleneck.findings(d)), "")


def test_free_lanes_name_the_commonest_skip_and_the_flow_tab() -> None:
    line = bottleneck(doc(in_use=0, skips={"issue not ready": 4, "too big": 1}))
    assert "Lanes stand free 100%" in line
    assert "issue not ready" in line
    assert "Look in Flow (Not picked)" in line


def test_free_lanes_with_nothing_waiting_point_to_the_board() -> None:
    assert "Look in Board" in bottleneck(doc(in_use=0))


def test_slow_merging_names_the_merge_pass_reason() -> None:
    line = bottleneck(doc(engine_h=0.5, wait_h=3.0))
    assert "PRs wait longer to merge (3.0 h)" in line
    assert "checks are red" in line
    assert "Look in Needs you and Flow" in line


def test_slow_engine_points_to_history() -> None:
    line = bottleneck(doc(engine_h=2.0, wait_h=0.1))
    assert "The engine is the slow stage (2.0 h per delivery)" in line
    assert "Look in History" in line


def test_many_failures_lead_the_panel() -> None:
    line = bottleneck(doc(failed=9, opened=1, engine_h=1.0, wait_h=0.3))
    assert "90% of deliveries fail" in line


def test_no_finding_says_so() -> None:
    assert stats_bottleneck.findings(doc(engine_h=None)) == []
    assert "none stands out" in shown(doc(engine_h=None))


def test_dependency_waits_rank_below_held_files() -> None:
    """Free lanes caused only by dependencies come after a stall someone can act on (PR #1448)."""
    slow_engine = {"in_use": 1, "engine_h": 1.0, "wait_h": 0.6}
    assert HELD in bottleneck(doc(**slow_engine, skips={HELD: 3}))
    waits = stats_bottleneck.findings(doc(**slow_engine, skips={DEPENDS: 3}))
    assert "The engine is the slow stage" in waits[0]
    assert any(DEPENDS in line for line in waits[1:])


def test_an_actionable_kind_is_named_before_a_larger_dependency_count() -> None:
    assert HELD in bottleneck(doc(in_use=0, skips={DEPENDS: 9, HELD: 2}))


def shown(d: dict[str, object]) -> str:
    """The box as a terminal 140 columns wide would show it, without colour."""
    console = Console(width=140, record=True, color_system=None)
    console.print(stats_box.panel(d))
    return console.export_text()


EFFECTS: dict[str, object] = {
    "yield": {"started": [4, 4], "merged": [3, 3], "again": [1, 0]},
    "red": {"minutes": [10.0, 0.0]},
    "diagnosed": {"pr": [1], "issue": [1], "none": [0]},
    "before": {"started": 8, "merged": 4, "again": 3, "red": 10.0, "diagnosed": 2},
}


def test_box_shows_the_figures_as_a_table_in_the_demo_order() -> None:
    """Criterion 1: one column per figure, names above, a divider before the compared four."""
    text = shown({**doc(), **EFFECTS})
    header = text.splitlines()[0]
    names = [
        "Merged", "Per hour", "Lanes busy", "Failed", "Engine", "To merge",
        "│", "Merged/start", "Started again", "Main red", "Diagnosed",
    ]  # fmt: skip
    places = [header.index(name) for name in names]
    assert places == sorted(places)
    values = text.splitlines()[1]
    assert values.split()[:3] == ["24", "h", "6"]
    assert "100% of 3" in values
    assert "30 min" in values
    assert "12 min" in values


def test_box_compares_the_last_four_with_the_span_before() -> None:
    """Criterion 2: a grey row of the span before; green when better, red when worse, plain when equal."""
    figs = stats_box.figures({**doc(), **EFFECTS})
    effect = {f.label: f for f in figs[stats_box.OWN :]}
    assert (effect["Merged/start"].value, effect["Merged/start"].before) == ("0.75", "0.50")
    assert effect["Merged/start"].better is True
    assert effect["Started again"].better is True  # 1 against 3, lower is better
    assert effect["Main red"].better is None  # 10 min both times
    assert effect["Diagnosed"].better is None
    worse = stats_box.compare("Main red", 30, 10, "{:.0f} min", low_is_better=True)
    assert worse.better is False
    assert all(not f.before for f in figs[: stats_box.OWN])
    assert "before" in shown({**doc(), **EFFECTS}).splitlines()[2]


def test_box_colours_the_figure_and_greys_the_span_before() -> None:
    """Criterion 2: the colour sits on the figure itself; the span before stays dim."""
    console = Console(width=140, record=True, color_system="truecolor")
    console.print(stats_box.table(stats_box.figures({**doc(), **EFFECTS}), 24))
    styled = console.export_text(styles=True)
    assert "\x1b[1;32m0.75" in styled  # bold green
    assert "\x1b[2m0.50" in styled  # dim


def test_box_lists_the_findings_one_line_each_with_where_to_look_on_the_right() -> None:
    """Criterion 3: under a rule, the bottleneck and up to two more, each on one line."""
    lines = shown(doc(in_use=1, engine_h=1.0, wait_h=0.6, skips={DEPENDS: 3})).splitlines()
    rule = next(i for i, line in enumerate(lines) if set(line.strip()) == {"─"})
    found = [line for line in lines[rule + 1 :] if line.strip()]
    assert found[0].startswith("Bottleneck")
    assert "The engine is the slow stage" in found[0]
    assert found[0].rstrip().endswith("→ History for the slowest deliveries")
    assert found[1].startswith("Also")
    assert found[1].rstrip().endswith("→ Flow (Not picked)")
    assert len(found) == 2


def turned(kind: str, minutes_ago: int) -> dict[str, object]:
    return {"event_type": f"main.{kind}", "occurred_at": at(minutes_ago), "task_id": "", "payload": {}}


def test_box_notes_how_often_main_turned_red_and_how_many_diagnoses_got_a_fix() -> None:
    """Issue #2176: "14 min (3 times)" under Main red and "7 (4 fixed)" under Diagnosed, as in the demo."""
    events = [turned("red", 300), turned("green", 290), turned("red", 200), turned("green", 196)]
    events += [turned("red", 100), turned("green", 100), turned("red", 3000), turned("green", 2990)]
    red = stats_series.series(stats_series.Recorded(events), [], start=START, hours=24, now=NOW)["red"]
    record = {**EFFECTS, "red": red, "diagnosed": {"pr": [3, 1], "issue": [2, 1], "none": [0, 0]}}
    effect = {f.label: f.value for f in stats_box.figures({**doc(), **record})}
    assert effect["Main red"] == f"14 min (3{stats_box.TIMES})"
    assert effect["Diagnosed"] == "7 (4 fixed)"
    assert f"14 min (3{stats_box.TIMES})" in shown({**doc(), **record})


def test_main_red_carries_no_note_when_main_stayed_green() -> None:
    effect = {f.label: f.value for f in stats_box.figures({**doc(), **EFFECTS, "red": {"minutes": [0.0]}})}
    assert effect["Main red"] == "0 min"
