"""The stall watch names a stuck PR or issue within minutes (issue #1606)."""

from __future__ import annotations

import ast
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.merge.gate import merge_pass
from dev_org.core.observe.watch import stall_memory
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.entries.commands import needs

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


def test_held_or_draft_prs_break_no_rule_and_a_conflicting_one_only_its_own() -> None:
    snaps = [
        {"number": 1, "checks": "SUCCESS", "needs_human": True},
        {"number": 2, "checks": "FAILURE", "draft": True},
        {"number": 3, "checks": "SUCCESS", "mergeable": "CONFLICTING"},
    ]
    assert stall_watch.broken_rules(snaps) == [stall_watch.Broken(stall_watch.CONFLICT_LEFT, "PR #3")]


def test_lane_on_closed_issue_and_repeated_skip(tmp_path: Path) -> None:
    lanes = [{"issue": 1500, "state": "running", "issue_state": "closed"}]
    skips = {"issue #1400": 11, "issue #1401": 3}
    events = _replay([(0, []), (10, [])], tmp_path / "s.json", lanes=lanes, skips=skips)
    assert sorted(p["rule"] for _, p in events) == ["lane-on-closed-issue", "skipped-again"]


def _issue_1600_lane(issue_state: str) -> dict[str, object]:
    """The lane of issue #1600 on 18 Dec: its attempt started at 09.00 and kept running."""
    return {
        "issue": 1600,
        "attempt": "att-1600-1",
        "state": "running",
        "issue_state": issue_state,
        "started_at": T0.isoformat(),
    }


def test_closed_issue_with_a_running_attempt_names_issue_attempt_and_age(tmp_path: Path) -> None:
    """A running attempt on a closed issue stalls once its limit has passed, naming all three."""
    lanes = [_issue_1600_lane("closed")]
    events = _replay([(m, []) for m in range(30, 45, 5)], tmp_path / "s.json", lanes=lanes)
    assert len(events) == 1
    event, payload = events[0]
    assert event == "flow.stalled"
    assert payload["rule"] == stall_watch.LANE_ON_CLOSED
    assert payload["subject"] == "issue #1600"
    assert payload["attempt"] == "att-1600-1"
    assert payload["age_seconds"] == 600
    assert payload["attempt_age_seconds"] == 40 * 60


def test_issue_1600_trace_is_caught_within_fifteen_minutes(tmp_path: Path) -> None:
    """Replay issue #1600: open for 20 minutes, then closed while its attempt ran on for 514 minutes."""
    closed_at = 20
    passes = [(m, [_issue_1600_lane("open" if m < closed_at else "closed")]) for m in range(0, 534, 2)]
    events: list[tuple[int, str, dict]] = []
    path = tmp_path / "s.json"
    for minute, lanes in passes:
        stall_watch.tend(
            stall_watch.broken_rules([], lanes=lanes),
            T0 + timedelta(minutes=minute),
            "nothing to merge",
            lambda e, p, m=minute: events.append((m, e, p)),
            path,
        )
    assert [(e, p["subject"]) for _, e, p in events] == [("flow.stalled", "issue #1600")]
    assert events[0][0] - closed_at <= 15


def test_running_attempt_on_an_open_issue_never_breaks_the_rule(tmp_path: Path) -> None:
    """An attempt that runs for hours on an open issue is ordinary work, not a stall."""
    lanes = [_issue_1600_lane("open"), {**_issue_1600_lane("OPEN"), "issue": 1601}]
    assert stall_watch.broken_rules([], lanes=lanes) == []
    assert _replay([(m, []) for m in range(0, 600, 30)], tmp_path / "s.json", lanes=lanes) == []


def test_merge_pass_runs_the_watch(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The real merge pass hook calls the watch with the pass's snapshots."""
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "s.json")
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
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "s.json")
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
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", path)
    lines = needs.stall_lines(stall_memory.open_stalls(T0 + timedelta(minutes=30)))
    assert lines == ["STALLED 1", "PR #1573  stalled: red and not handed back, 30 min"]


def test_dec_18_replay_names_green_pr_behind_conflict(tmp_path: Path) -> None:
    """PR #1187 conflicts ahead of green PR #1597: one stall within 15 minutes (issue #1621)."""
    blocker = {"number": 1187, "checks": "SUCCESS", "mergeable": "CONFLICTING"}
    green = {"number": 1597, "checks": "SUCCESS", "mergeable": "MERGEABLE", "auto_merge_armed": True}
    events = _replay([(m, [blocker, green]) for m in range(0, 16, 3)], tmp_path / "s.json")
    stalls = [p for e, p in events if e == "flow.stalled" and p["rule"] == stall_watch.GREEN_BEHIND_BLOCKER]
    assert len(stalls) == 1
    assert stalls[0]["subject"] == "PR #1597"
    assert stalls[0]["blocked_by"] == "PR #1187"
    assert stalls[0]["age_seconds"] == 15 * 60


def test_queue_without_blocker_records_nothing(tmp_path: Path) -> None:
    """Green PRs with nothing in conflict ahead of them are no stall."""
    snaps = [{"number": n, "checks": "SUCCESS", "auto_merge_armed": True} for n in (1, 2)]
    assert _replay([(m, snaps) for m in range(0, 40, 5)], tmp_path / "s.json") == []


FIXTURE = Path(__file__).parent / "fixtures" / "stall_red_ready_pr.jsonl"


def _fixture_passes() -> list[tuple[int, list[dict[str, object]]]]:
    lines = FIXTURE.read_text(encoding="utf-8").splitlines()
    return [(int(row["minute"]), row["snapshots"]) for row in map(json.loads, lines) if row]


def _red_stalls(events: list[tuple[str, dict]]) -> list[dict]:
    return [p for e, p in events if e == "flow.stalled" and p["rule"] == stall_watch.RED_READY_PR]


def test_stall_watch_catches_red_ready_pr_replay(tmp_path: Path) -> None:
    """PR #1573's trace of 18 Dec: one red-ready-pr stall naming the check and its error (issue #1629)."""
    stalls = _red_stalls(_replay(_fixture_passes(), tmp_path / "s.json"))
    assert len(stalls) == 1
    stall = stalls[0]
    assert stall["subject"] == "PR #1573"
    assert stall["check"] == "test"
    assert stall["error"] == (
        "FAILED tests/test_merge_pass.py::test_hold_names_reason - AssertionError: reason hidden"
    )
    limit = stall_watch.RED_READY_PR_LIMIT.total_seconds()
    assert limit <= int(stall["age_seconds"]) <= limit + 15 * 60


def test_stall_watch_ignores_cancelled_and_running_checks(tmp_path: Path) -> None:
    """A cancelled, queued or running check, or one not required, is never red."""
    runs = [
        {"name": "test", "status": "completed", "conclusion": "cancelled"},
        {"name": "lint", "status": "in_progress", "conclusion": None},
        {"name": "build", "status": "queued"},
        {"name": "extra", "status": "completed", "conclusion": "failure", "required": False},
    ]
    snaps = [{"number": 1573, "check_runs": runs}]
    assert stall_watch.red_ready_prs(snaps) == []
    assert _red_stalls(_replay([(m, snaps) for m in range(0, 200, 10)], tmp_path / "s.json")) == []


def test_red_ready_pr_younger_than_limit_gives_no_record(tmp_path: Path) -> None:
    """The limit is a named setting with a default; a red PR younger than it is no stall."""
    assert stall_watch.LIMITS[stall_watch.RED_READY_PR] == stall_watch.RED_READY_PR_LIMIT
    assert timedelta(minutes=30) == stall_watch.RED_READY_PR_LIMIT
    young = [(m, snaps) for m, snaps in _fixture_passes() if m <= 30]
    assert _red_stalls(_replay(young, tmp_path / "s.json")) == []


def test_red_draft_pr_is_not_a_red_ready_pr() -> None:
    runs = [{"name": "test", "status": "completed", "conclusion": "failure"}]
    assert stall_watch.red_ready_prs([{"number": 1, "draft": True, "check_runs": runs}]) == []


def test_watch_error_never_stops_the_pass(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A sink that raises inside the watch still leaves the pass's reason, and no PR is touched."""
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "s.json")
    snaps = [
        {"number": 1187, "checks": "SUCCESS", "mergeable": "CONFLICTING"},
        {"number": 1597, "checks": "SUCCESS", "auto_merge_armed": True},
    ]
    stall_watch.watch_pass(snaps, "first", lambda _e, _p: None, T0)

    def broken_sink(_event: str, _payload: dict[str, object]) -> None:
        raise RuntimeError

    assert stall_watch.watch_pass(snaps, "pass", broken_sink, T0 + timedelta(minutes=20)) == "pass"


def test_no_function_in_the_watch_is_over_complexity_ten() -> None:
    """Every function in the watch's file stays within complexity 10 (issue #2554)."""
    tree = ast.parse(Path(stall_watch.__file__).read_text(encoding="utf-8"))
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]
    over = {node.name: complexity(node) for node in functions if complexity(node) > 10}
    assert functions
    assert over == {}


def test_each_rule_in_the_table_is_checked_once_per_pass(monkeypatch) -> None:
    """Every checker in the rule table runs once a pass, and a new entry runs with no other change."""
    calls: list[str] = []

    def counted(name: str, rule):
        def check(facts: stall_watch.PassFacts) -> list[stall_watch.Broken]:
            calls.append(name)
            return rule(facts)

        return check

    def extra(facts: stall_watch.PassFacts) -> list[stall_watch.Broken]:
        calls.append("extra")
        return [stall_watch.Broken("extra-rule", f"{len(facts.snapshots)} PRs")]

    names = [rule.__name__ for rule in stall_watch.RULES]
    table = [counted(rule.__name__, rule) for rule in stall_watch.RULES]
    monkeypatch.setattr(stall_watch, "RULES", (*table, extra))
    snaps = [{"number": 1, "checks": "SUCCESS"}, {"number": 2, "checks": "FAILURE"}]

    broken = stall_watch.broken_rules(snaps, now=T0)

    assert len(names) == len(set(names)) == 10
    assert calls == [*names, "extra"]
    assert broken[-1] == stall_watch.Broken("extra-rule", "2 PRs")
    assert stall_watch.Broken(stall_watch.GREEN_NOT_ARMED, "PR #1") in broken
    assert stall_watch.Broken(stall_watch.RED_NOT_HANDED_BACK, "PR #2") in broken


def _fixed(**extra: object) -> dict[str, object]:
    """PR #4679 fixed and green after a change request, its reviewer asked again (issue #4965)."""
    due = {"reviewer": "supervisor", "hours": 1.0}
    return {"number": 4679, "head_sha": "new", "checks": "SUCCESS", "rereview_due": due, **extra}


def test_fixed_pr_waiting_for_its_reviewer_stalls_after_two_hours(tmp_path: Path) -> None:
    """The stall names the reviewer, the files the PR holds and the issues it blocks."""
    snap = _fixed(changed_paths=["src/dev_org/core/merge/gate/ci_hold.py"], blocks=[4938])
    events = _replay([(0, [snap]), (119, [snap]), (121, [snap])], tmp_path / "s.json")
    stalls = [p for e, p in events if e == "flow.stalled"]
    assert [p["rule"] for p in stalls] == [stall_watch.REREVIEW_OVERDUE]
    assert stalls[0]["subject"] == "PR #4679"
    detail = str(stalls[0]["detail"])
    assert "supervisor" in detail
    assert "src/dev_org/core/merge/gate/ci_hold.py" in detail
    assert "#4938" in detail


def test_pr_without_a_fix_since_the_request_is_no_rereview_stall() -> None:
    snap = {"number": 4679, "head_sha": "old", "checks": "SUCCESS", "labels": ["needs:human"]}
    rules = {b.rule for b in stall_watch.broken_rules([snap], now=T0)}
    assert stall_watch.REREVIEW_OVERDUE not in rules
