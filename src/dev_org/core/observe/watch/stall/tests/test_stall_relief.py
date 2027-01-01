"""The merge pass passes over a PR that blocks green ones behind it (issue #1636)."""

from __future__ import annotations

import ast
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

from dev_org.adapters.agents import quality_python
from dev_org.core.merge.gate import merge_pass
from dev_org.core.observe.watch.stall import relief as stall_relief
from dev_org.core.observe.watch.stall import watch as stall_watch

if TYPE_CHECKING:
    from collections.abc import Sequence

    import pytest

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
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", path)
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


#: The trace of issue #4562: one pass armed PR #4539 and named it as blocked for the time before.
ARMED_TRACE = (
    (Path(__file__).resolve().parents[7] / "tests") / "fixtures" / "stalls" / "green_armed_behind_red.jsonl"
)


def _armed_stall() -> tuple[str, str, datetime, datetime]:
    """The trace's stalled PR and its blocker, when the wait began, and when the watch named it."""
    record = json.loads(ARMED_TRACE.read_text(encoding="utf-8").splitlines()[0])
    payload, named_at = record["payload"], datetime.fromisoformat(record["occurred_at"])
    assert payload["rule"] == stall_relief.RULE
    assert f"armed auto-merge for {payload['subject']}:" in payload["reason"]
    subject, blocker = (payload[key].removeprefix("PR #") for key in ("subject", "blocked_by"))
    return subject, blocker, named_at - timedelta(seconds=payload["age_seconds"]), named_at


def _named_behind(
    passes: Sequence[tuple[datetime, bool, tuple[str, ...]]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> list[tuple[datetime, object]]:
    """Run the real hook once per pass; each PR named as blocked, with the time of the pass.

    A pass is its time, whether GitHub's list already shows the PR armed, and the PRs it arms.
    """
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "s.json")
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    subject, blocker, _, _ = _armed_stall()
    named: list[tuple[datetime, object]] = []
    for now, listed_armed, arms in passes:
        red = {"number": blocker, "checks": "FAILURE"}
        green = {"number": subject, "checks": "SUCCESS", "auto_merge_armed": listed_armed}
        decision = SimpleNamespace(reason="r", armed_prs=arms)

        def record(event: str, payload: dict[str, object], at: datetime = now) -> None:
            if event == "flow.stalled" and payload["rule"] == stall_relief.RULE:
                named.append((at, payload["subject"]))

        def run_once(_snaps: object, answer: SimpleNamespace = decision) -> SimpleNamespace:
            return answer

        live = stall_watch.LiveFacts(now=now)
        stall_watch.watched_pass([red, green], object(), run_once, record, live)
    return named


def test_the_replayed_pass_that_arms_a_green_pr_does_not_name_it_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replay of 26 Dec: PR #4539 waited unarmed 39 minutes, and the pass that armed it named it."""
    subject, blocker, began, named_at = _armed_stall()
    unarmed = [(began, False, ()), (named_at, False, ())]
    assert _named_behind(unarmed, tmp_path / "unarmed", monkeypatch) == [(named_at, f"PR #{subject}")]
    armed = [(began, False, ()), (named_at, False, (blocker, subject))]
    assert _named_behind(armed, tmp_path / "armed", monkeypatch) == []


def test_an_armed_pr_that_stays_behind_the_blocker_is_named_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Arming starts the wait afresh and never ends the watch: 15 more minutes behind is a stall."""
    subject, _, began, armed_at = _armed_stall()
    later = [armed_at + timedelta(minutes=minute) for minute in (3, 17, 18)]
    passes = [(began, False, ()), (armed_at, False, (subject,)), *((at, True, ()) for at in later)]
    assert _named_behind(passes, tmp_path, monkeypatch) == [(later[-1], f"PR #{subject}")]


#: The trace that reopened issue #4562: main refused to update green PR #4625, which waited for its engine.
REFUSED_TRACE = (
    (Path(__file__).resolve().parents[7] / "tests")
    / "fixtures"
    / "stalls"
    / "green_refused_update_behind_red.jsonl"
)


def _refused_stall() -> tuple[str, str, datetime, datetime]:
    """The trace's green PR, its blocker, when the wait began, and when the watch named it."""
    record = json.loads(REFUSED_TRACE.read_text(encoding="utf-8").splitlines()[0])
    payload, named_at = record["payload"], datetime.fromisoformat(record["occurred_at"])
    assert payload["rule"] == stall_relief.RULE
    subject, blocker = (payload[key].removeprefix("PR #") for key in ("subject", "blocked_by"))
    assert f"#{subject} not updated, handed to its engine" in payload["reason"]
    return subject, blocker, named_at - timedelta(seconds=payload["age_seconds"]), named_at


def _rules_named(refused: tuple[str, ...], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Replay the trace's two passes through the real hook; the rules named for the green PR."""
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "s.json")
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    subject, blocker, began, named_at = _refused_stall()
    named: list[object] = []

    def record(event: str, payload: dict[str, object]) -> None:
        if event == "flow.stalled" and payload["subject"] == f"PR #{subject}":
            named.append(payload["rule"])

    def run_once(_snaps: object) -> SimpleNamespace:
        return SimpleNamespace(reason="r", armed_prs=(), refused_prs=refused)

    for now in (began, named_at):
        snaps = [{"number": blocker, "checks": "FAILURE"}, {"number": subject, "checks": "SUCCESS"}]
        stall_watch.watched_pass(snaps, object(), run_once, record, stall_watch.LiveFacts(now=now))
    return named


def test_the_replayed_pr_whose_update_main_refused_is_not_named_behind_a_blocker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replay of 26 Dec 09:32 UTC: PR #4625 waited for its engine to rebase, not for the PR ahead."""
    subject, _, _, _ = _refused_stall()
    before = _rules_named((), tmp_path / "before", monkeypatch)
    assert stall_relief.RULE in before
    assert _rules_named((subject,), tmp_path / "after", monkeypatch) == []
