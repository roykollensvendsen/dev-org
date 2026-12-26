"""A red CI run on an open delivery PR goes back to the engine (issue #1350)."""

from __future__ import annotations

import ast
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.agents.quality_python import complexity
from dev_org.commands import work
from dev_org.core import ci_handback, ready_on_ci_round, red_pr_sweep
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.ci_handback import (
    CI_EVENT,
    CI_HEADING,
    GAVE_UP_EVENT,
    CiHandback,
    RedRun,
    failing_tests,
    log_tail,
    red_run,
    review_or_ci,
)
from dev_org.core.labels import PARTIAL_LABEL
from dev_org.core.review_retry import ReviewRetry
from dev_org.core.stall import watch as stall_watch
from dev_org.gateway import github_ci_handback
from dev_org.gateway.github import ci
from dev_org.gateway.github_ci_handback import PartialPr, give_up_on, partial_pr, red_run_source, releases

if TYPE_CHECKING:
    from collections.abc import Mapping

    from dev_org.core.sent_back import SentBack

HEAD = "abc123def4567890"
LOG = "\n".join(f"line {n}" for n in range(1, 121)) + "\n\x1b[31mFAILED tests/test_x.py::test_y\x1b[0m"


class FakeGitHub:
    """A stand-in PR source, shaped as the GitHub gateway reports it."""

    def __init__(self) -> None:
        self.head = HEAD
        self.running = False
        self.failed_on = HEAD
        self.labels: list[tuple[str, str]] = []
        self.comments: list[tuple[str, str]] = []
        self.drafts: list[str] = []
        self.run = 1

    def list_open_prs(self) -> list[dict[str, object]]:
        return [
            {"number": "1343", "branch": "devorg/1335-hub-at-home", "draft": False, "head_sha": self.head}
        ]

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        assert pr == "1343"
        return [
            {"name": "tests", "job_id": "9", "run_id": str(self.run), "head_sha": self.failed_on, "log": LOG}
        ]

    def checks_in_progress(self, *, pr: str) -> bool:
        assert pr == "1343"
        return self.running

    def mark_pr_draft(self, pr: str) -> None:
        self.drafts.append(pr)

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.append((external_id, label))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


def _issue() -> BoardIssue:
    return BoardIssue(
        external_id="1335",
        title="the hub at home",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        has_open_pr=True,
        body="## Why\n\nNeeded.\n",
    )


def _retry(github: FakeGitHub) -> ReviewRetry:
    step = CiHandback(source=red_run_source(lambda: github), give_up=give_up_on(lambda: github))
    return ReviewRetry(source=review_or_ci(lambda _issue: None, step))


def _round(retry: ReviewRetry, events: list[tuple[str, dict[str, object]]]) -> list[BoardIssue]:
    return retry.reopen([_issue()], started={"1335"}, running=[], emit=lambda t, p: events.append((t, p)))


def test_a_red_run_hands_the_engine_one_more_turn_with_the_log_tail() -> None:
    github = FakeGitHub()
    events: list[tuple[str, dict[str, object]]] = []
    issues = _round(_retry(github), events)
    assert [kind for kind, _ in events] == [CI_EVENT]
    body = issues[0].body
    assert CI_HEADING in body
    assert "PR #1343 failed the check tests" in body
    assert "FAILED tests/test_x.py::test_y" in body
    assert "\x1b[" not in body
    assert "line 41\n" not in body
    assert "line 42\n" in body
    assert not issues[0].has_open_pr


def test_the_same_red_run_is_handed_back_once() -> None:
    github = FakeGitHub()
    retry = _retry(github)
    events: list[tuple[str, dict[str, object]]] = []
    _round(retry, events)
    _round(retry, events)
    assert [kind for kind, _ in events] == [CI_EVENT]


def test_after_two_turns_the_pr_becomes_partial_and_the_issue_is_released() -> None:
    github = FakeGitHub()
    retry = _retry(github)
    events: list[tuple[str, dict[str, object]]] = []
    for run in (1, 2, 3, 4):
        github.run = run
        started = {"1335"}
        retry.reopen([_issue()], started=started, running=[], emit=lambda t, p: events.append((t, p)))
        if run == 3:
            assert started == set()
    assert [kind for kind, _ in events] == [CI_EVENT, CI_EVENT, GAVE_UP_EVENT]
    assert github.labels == [("1343", "partial")]
    assert github.drafts == ["1343"]
    assert len(github.comments) == 1
    assert "`tests`" in github.comments[0][1]


def test_no_hand_back_while_a_run_is_in_progress() -> None:
    github = FakeGitHub()
    github.running = True
    events: list[tuple[str, dict[str, object]]] = []
    _round(_retry(github), events)
    assert events == []


def test_no_hand_back_after_a_newer_push() -> None:
    github = FakeGitHub()
    github.failed_on = "0ld0ld0ld"
    events: list[tuple[str, dict[str, object]]] = []
    _round(_retry(github), events)
    assert events == []


def test_red_run_and_log_tail_decide_alone() -> None:
    jobs = [{"name": "tests", "run_id": "7", "head_sha": HEAD, "log": "x"}]
    assert red_run(pr="1", head_sha=HEAD, jobs=jobs, in_progress=True) is None
    assert red_run(pr="1", head_sha="other", jobs=jobs, in_progress=False) is None
    found = red_run(pr="1", head_sha=HEAD, jobs=jobs, in_progress=False)
    assert found is not None
    assert found.check == "tests"
    assert log_tail("\x1b[1;32mok\x1b[0m\nb\nc", lines=2) == "b\nc"


def test_the_work_loop_wires_the_red_ci_step() -> None:
    loop = BoardLoop(fetch=list, deliver=lambda _issue: "", on_event=lambda _t, _p: None)
    work.wire_steps(loop, "owner/repo")
    assert loop.review_retry is not None
    assert loop.review_retry.source.__qualname__.startswith("review_or_ci")


def test_the_failed_job_reader_stays_in_short_steps() -> None:
    """Every function that reads a PR's failed CI jobs stays at complexity 10 or less (issue #2365)."""
    source = Path(ci.__file__).read_text(encoding="utf-8")
    funcs = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)]
    too_complex = {func.name: complexity(func) for func in funcs if complexity(func) > 10}
    assert {"failed_check_jobs", "main_failed_logs"} <= {func.name for func in funcs}
    assert too_complex == {}


def test_closing_a_red_partial_pr_decides_without_github() -> None:
    """Which PR is a partial delivery, and whether it is closed, decided alone (issue #2387)."""
    pr: dict[str, object] = {
        "number": "9",
        "branch": "devorg/42-x",
        "head_sha": HEAD,
        "labels": [PARTIAL_LABEL],
    }
    assert partial_pr(pr) == PartialPr("42", "9", "devorg/42-x", HEAD)
    assert partial_pr({**pr, "labels": []}) is None
    assert partial_pr({**pr, "branch": "feature/x"}) is None
    assert releases(held=False, red_checks=["tests"], ready=True)
    assert not releases(held=True, red_checks=["tests"], ready=True)
    assert not releases(held=False, red_checks=[], ready=True)
    assert not releases(held=False, red_checks=["tests"], ready=False)


def test_closing_a_red_partial_pr_stays_in_short_steps() -> None:
    """Every function closing a red partial PR stays at complexity 10 or less (issue #2387)."""
    source = Path(github_ci_handback.__file__).read_text(encoding="utf-8")
    funcs = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)]
    names = {"release", "partial_pr", "releases", "_release_if_red"}
    assert names <= {func.name for func in funcs}
    assert {
        func.name: complexity(func) for func in funcs if func.name in names and complexity(func) > 10
    } == {}


_CARGO_LOG = Path(__file__).parent / "fixtures" / "cargo_ci_job_log.txt"


def test_a_cargo_job_log_names_its_two_failed_tests_in_order() -> None:
    """Cargo's coloured ``test <path> ... FAILED`` lines give full paths, in order (issue #3286)."""
    log = _CARGO_LOG.read_text(encoding="utf-8")

    assert failing_tests(log) == ("parser::tests::rejects_empty", "tests::subtracts")


def test_cargo_failures_list_does_not_repeat_a_test() -> None:
    """The indented ``failures:`` list after the result lines names nothing twice (issue #3286)."""
    log = (
        "test tests::subtracts ... FAILED\n"
        "test tests::subtracts ... FAILED\n"
        "failures:\n"
        "    tests::subtracts\n"
        "    tests::other\n"
        "test result: FAILED. 0 passed; 1 failed\n"
    )

    assert failing_tests(log) == ("tests::subtracts",)


def test_a_pytest_job_log_names_the_same_tests_as_before() -> None:
    """The pytest ``FAILED`` and ``ERROR`` lines are read as before cargo's were (issue #3286)."""
    log = (
        "2026-12-23T10:00:00Z FAILED tests/test_a.py::test_one - AssertionError\n"
        "\x1b[31mERROR tests/test_b.py::test_two\x1b[0m - fixture\n"
        "FAILED tests/test_a.py::test_one - AssertionError\n"
    )

    assert failing_tests(log) == ("tests/test_a.py::test_one", "tests/test_b.py::test_two")


# Issue #3346: on 23 December main went red at 09.56 UTC, and PR #3333, PR #3332, PR #3311
# and PR #3308 all failed `checks (3.14)` with it. The merge pass at 10.44 UTC found
# PR #3333 red and ready for 30 minutes. The step had judged each run main's once and never
# looked again, so the PRs would stay red even after main was fixed.
TRACE_PRS = ("3333", "3332", "3311", "3308")
TRACE_CHECK = "checks (3.14)"
MAIN_TEST = "tests/test_test_durations.py::test_most_test_files_have_a_measured_time"
TRACE_T0 = datetime(2026, 12, 23, 10, 14, tzinfo=UTC)


def _trace_snapshot(pr: str, conclusion: str = "FAILURE") -> dict[str, object]:
    """PR ``pr`` as the merge pass saw it: ready, its required check finished as ``conclusion``."""
    run = {"name": TRACE_CHECK, "status": "COMPLETED", "conclusion": conclusion}
    return {"number": int(pr), "check_runs": [run]}


def _trace_step(on_main: list[str], refresh: object) -> CiHandback:
    """The loop's red-CI step over the four PRs; issue GH-N holds PR #N in this replay."""

    def source(issue: BoardIssue) -> RedRun:
        pr = issue.external_id.removeprefix("GH-")
        return RedRun(pr=pr, check=TRACE_CHECK, run_id="7", head_sha=f"h{pr}", log=f"FAILED {MAIN_TEST}")

    return CiHandback(
        source=source,
        give_up=lambda _red: None,
        main_failures=lambda: list(on_main),
        emit=lambda _event, _payload: None,
        refresh=refresh,  # type: ignore[arg-type]
    )


def _trace_issues() -> list[BoardIssue]:
    return [BoardIssue(external_id=f"GH-{pr}", title="", has_open_pr=True) for pr in TRACE_PRS]


def test_trace_3346_red_ready_pr_is_relieved_once_main_is_fixed(tmp_path: Path) -> None:
    """Replay of 23 Dec: PR #3333 stalls red from main, then main's fix brings it up to date."""
    snaps = {pr: _trace_snapshot(pr) for pr in TRACE_PRS}
    on_main, refreshed = [MAIN_TEST], []
    events: list[tuple[str, dict[str, object]]] = []

    def refresh(red: RedRun) -> None:
        refreshed.append(red.pr)
        running = {"name": TRACE_CHECK, "status": "IN_PROGRESS"}
        snaps[red.pr] = {"number": int(red.pr), "check_runs": [running]}

    step = _trace_step(on_main, refresh)

    def look(minute: int) -> list[SentBack | None]:
        sent = [step(issue) for issue in _trace_issues()]
        broken = stall_watch.red_ready_prs(list(snaps.values()))
        now = TRACE_T0 + timedelta(minutes=minute)
        stall_watch.tend(broken, now, "no mergeable PR", lambda e, p: events.append((e, p)), tmp_path / "s")
        return sent

    assert [look(minute) for minute in range(0, 35, 5)] == [[None] * 4] * 7
    stalled = [p for e, p in events if e == "flow.stalled" and p["subject"] == "PR #3333"]
    assert [(p["rule"], p["check"], p["error"]) for p in stalled] == [("red-ready-pr", TRACE_CHECK, "")]
    assert refreshed == []  # main is still red: nothing to bring up to date, nothing handed back

    on_main.clear()  # main's fix merged
    assert look(40) == [None] * 4
    assert refreshed == list(TRACE_PRS)
    assert stall_watch.red_ready_prs(list(snaps.values())) == []
    assert ("flow.unstalled", "red-ready-pr", "PR #3333") in [
        (e, p.get("rule"), p.get("subject")) for e, p in events
    ]
    assert look(45) == [None] * 4
    assert refreshed == list(TRACE_PRS)  # each PR is brought up to date once


def test_a_refused_refresh_after_main_is_fixed_hands_the_run_back() -> None:
    """When GitHub refuses the update, the run takes the usual path to the engine (issue #3346)."""
    on_main = [MAIN_TEST]

    def refused(_red: RedRun) -> None:
        msg = "GitHub refused to bring PR #3333 up to date with main"
        raise RuntimeError(msg)

    step = _trace_step(on_main, refused)
    issue = _trace_issues()[0]
    assert step(issue) is None
    on_main.clear()
    sent = step(issue)
    assert sent is not None
    assert (sent.pr, sent.event) == ("3333", CI_EVENT)


# Issue #3399: on 23 December PR #3354 stayed red and ready for 40 minutes. Its head was
# rerun once at 11.34 UTC and failed again; the loop drained for a new rig and restarted
# at 12.11 UTC, forgot that rerun, and reran the same head again at 12.14 UTC.
_DRAIN_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_rerun_again_after_drain.jsonl"
_DRAIN_ISSUE = BoardIssue(external_id="GH-3315", title="scenario run timings", has_open_pr=True)


def _drain_events() -> dict[str, dict[str, Any]]:
    """The replayed trace's events, the last of each type by its type."""
    lines = _DRAIN_TRACE.read_text(encoding="utf-8").splitlines()
    return {event["event_type"]: event for event in map(json.loads, lines)}


def _at(event: Mapping[str, Any]) -> datetime:
    return datetime.fromisoformat(str(event["occurred_at"]))


def _drain_step(reruns: list[RedRun], events: list[str]) -> CiHandback:
    """The restarted loop's red-CI step: it reads the head on its rerun, and remembers no rerun."""
    red = RedRun(**{k: v for k, v in _drain_events()["ci.rerun"]["payload"].items() if k != "tests"})
    return CiHandback(
        source=lambda _issue: red,
        give_up=lambda _red: None,
        rerun=reruns.append,
        emit=lambda event, _payload: events.append(event),
        rerun_heads=set(),  # the restart forgot the rerun of 11.34 UTC
    )


def test_trace_3399_the_restarted_loop_hands_pr_3354_back_and_the_stall_closes(tmp_path: Path) -> None:
    """Replay: after the restart PR #3354 goes to its engine, not to a second rerun, and the stall closes."""
    trace = _drain_events()
    stall = trace["flow.stalled"]["payload"]
    assert (stall["rule"], stall["subject"]) == ("red-ready-pr", "PR #3354")
    snaps = [_trace_snapshot("3354")]
    events: list[tuple[str, dict[str, object]]] = []

    def look(now: datetime) -> None:
        broken = stall_watch.red_ready_prs(snaps)
        stall_watch.tend(broken, now, "pass", lambda e, p: events.append((e, p)), tmp_path / "s")

    red_since, asked_at = _at(trace["merge.disarmed"]), _at(trace["ci.rerun"])
    for minute in range(0, int((asked_at - red_since).total_seconds() // 60), 5):
        look(red_since + timedelta(minutes=minute))  # the drain: no lane is free, the PR stays red
    reruns: list[RedRun] = []
    step_events: list[str] = []
    step = _drain_step(reruns, step_events)
    assert step.rerun_first(_DRAIN_ISSUE) is False  # the merge step's sweep, which needs no lane
    sent = step(_DRAIN_ISSUE)  # the first free lane after the restart
    assert reruns == []
    assert sent is not None
    assert (sent.pr, sent.event) == ("3354", CI_EVENT)
    assert step_events == ["ci.failed_again"]
    snaps[:] = [{"number": 3354, "check_runs": [{"name": TRACE_CHECK, "status": "IN_PROGRESS"}]}]
    look(asked_at + timedelta(minutes=5))  # the engine pushed a fix and its checks run
    closed = [(e, p.get("rule"), p.get("subject")) for e, p in events]
    assert ("flow.unstalled", "red-ready-pr", "PR #3354") in closed


def test_trace_3399_without_the_attempt_the_restarted_loop_reruns_pr_3354_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The replay can fail: ignore the run's attempt number and the rerun of 12.14 UTC comes back."""
    monkeypatch.setattr(ci_handback, "rerun_attempt", lambda _red: False)
    reruns: list[RedRun] = []
    step = _drain_step(reruns, [])
    assert step.rerun_first(_DRAIN_ISSUE) is True
    assert [(red.pr, red.attempt) for red in reruns] == [("3354", "2")]


# Issue #3449: on 23 December dev-org reran PR #3398's head three times (12.41, 13.19 and
# 13.50 UTC) and each run failed a real test. The early look on the stall asked no fourth
# rerun, yet the merge pass still said the PR waited for one, and red-ready-pr stalled.
_THRICE_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_ready_after_three_reruns.jsonl"
_THRICE_ISSUE = BoardIssue(external_id="GH-3213", title="a Rust project's quality tab", has_open_pr=True)
_THRICE_LOG = "FAILED src/dev_org/tui/tests/test_tui_quality_trend.py::test_the_coupling_trend - TypeError"


def _thrice_stall() -> dict[str, Any]:
    """The trace's red-ready-pr stall on PR #3398."""
    events = map(json.loads, _THRICE_TRACE.read_text(encoding="utf-8").splitlines())
    return next(e for e in events if e["payload"]["rule"] == "red-ready-pr")


def _thrice_step(reruns: list[RedRun], events: list[str]) -> CiHandback:
    """The red-CI step over PR #3398's fourth attempt, with no rerun remembered."""
    red = RedRun(pr="3398", check=TRACE_CHECK, run_id="51331445924", head_sha="7eebdb55", log=_THRICE_LOG)
    return CiHandback(
        source=lambda _issue: replace(red, attempt="4"),
        give_up=lambda _red: None,
        rerun=reruns.append,
        emit=lambda event, _payload: events.append(event),
        rerun_heads=set(),
    )


def test_trace_3449_pr_3398_goes_back_to_its_engine_and_red_ready_pr_closes(tmp_path: Path) -> None:
    """Replay: the early look reruns PR #3398 no more, the step hands it back, and the stall closes."""
    stall = _thrice_stall()
    assert (stall["payload"]["rule"], stall["payload"]["subject"]) == ("red-ready-pr", "PR #3398")
    stalled_at = datetime.fromisoformat(stall["occurred_at"])
    snaps = [_trace_snapshot("3398")]
    events: list[tuple[str, dict[str, object]]] = []

    def look(now: datetime) -> None:
        broken = stall_watch.red_ready_prs(snaps)
        stall_watch.tend(broken, now, "pass", lambda e, p: events.append((e, p)), tmp_path / "s")

    red_since = stalled_at - timedelta(seconds=stall["payload"]["age_seconds"])
    for minute in range(0, 40, 5):
        look(red_since + timedelta(minutes=minute))
    reruns: list[RedRun] = []
    step_events: list[str] = []
    step = _thrice_step(reruns, step_events)
    assert step.rerun_first(_THRICE_ISSUE) is False  # the sweep's early look: no fourth rerun
    sent = step(_THRICE_ISSUE)  # the loop's step, with the next free lane
    assert reruns == []
    assert sent is not None
    assert (sent.pr, sent.event) == ("3398", CI_EVENT)
    snaps[:] = [{"number": 3398, "check_runs": [{"name": TRACE_CHECK, "status": "IN_PROGRESS"}]}]
    look(stalled_at + timedelta(minutes=5))  # the engine pushed a fix and its checks run
    closed = [(e, p.get("rule"), p.get("subject")) for e, p in events]
    assert ("flow.unstalled", "red-ready-pr", "PR #3398") in closed


# Issue #3483: on 23 December PR #3447 failed its test group `checks (3.14, 1)`, and the
# required gate `checks (3.14)` went red after it. The hand-back read the gate alone, whose
# log names no test, so the engine got nothing to fix and red-ready-pr stalled at 16.45 UTC.
_GATE_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_ready_gate_without_tests.jsonl"
_GATE_ISSUE = BoardIssue(
    external_id="GH-3437", title="test runs keep their temporary files", has_open_pr=True
)
_GROUP_TEST = "tests/test_child_runs_use_the_helper.py::test_every_child_pytest_goes_through_the_helper"
_GATE_LOG = "##[error]a test group failed or was cancelled; this aggregate gate is red\n"
_GROUP_LOG = f"2026-12-23T15:56:32Z FAILED {_GROUP_TEST} - AssertionError\n" + "server stopped\n" * 100


def _gate_events() -> dict[str, dict[str, Any]]:
    lines = _GATE_TRACE.read_text(encoding="utf-8").splitlines()
    return {event["event_type"]: event for event in map(json.loads, lines)}


def _gate_jobs(*, with_group: bool) -> list[dict[str, object]]:
    """PR #3447's failed jobs as the gateway reads them: the required gate, then its test group."""
    red = _gate_events()["ci.failed_again"]["payload"]
    job = {"head_sha": red["head_sha"], "run_id": red["run_id"], "run_attempt": red["attempt"]}
    gate = {**job, "name": red["check"], "log": _GATE_LOG}
    group = {**job, "name": "checks (3.14, 1)", "log": _GROUP_LOG, "required": False}
    return [gate, group] if with_group else [gate]


def _gate_handback(*, with_group: bool) -> tuple[SentBack | None, list[dict[str, object]]]:
    head = str(_gate_events()["ci.failed_again"]["payload"]["head_sha"])
    red = ci_handback.red_run(
        pr="3447", head_sha=head, jobs=_gate_jobs(with_group=with_group), in_progress=False
    )
    payloads: list[dict[str, object]] = []
    step = CiHandback(
        source=lambda _issue: red,
        give_up=lambda _red: None,
        rerun=lambda _red: None,
        emit=lambda _event, payload: payloads.append(payload),
    )
    return step(_GATE_ISSUE), payloads


def test_trace_3483_pr_3447_goes_back_with_its_failed_test_and_red_ready_pr_closes(tmp_path: Path) -> None:
    """Replay: the hand-back names the group's failed test, so the engine can fix it and the stall closes."""
    stall = _gate_events()["flow.stalled"]
    assert (stall["payload"]["rule"], stall["payload"]["subject"]) == ("red-ready-pr", "PR #3447")
    stalled_at = datetime.fromisoformat(stall["occurred_at"])
    snaps = [_trace_snapshot("3447")]
    events: list[tuple[str, dict[str, object]]] = []

    def look(now: datetime) -> None:
        stall_watch.tend(
            stall_watch.red_ready_prs(snaps), now, "pass", lambda e, p: events.append((e, p)), tmp_path / "s"
        )

    for minute in range(0, 35, 5):
        look(stalled_at - timedelta(seconds=stall["payload"]["age_seconds"]) + timedelta(minutes=minute))
    sent, payloads = _gate_handback(with_group=True)
    assert sent is not None
    assert (sent.pr, sent.event, sent.review.author) == ("3447", CI_EVENT, "checks (3.14)")
    assert f"- `{_GROUP_TEST}`" in sent.review.body
    assert [p["tests"] for p in payloads] == [[_GROUP_TEST]]
    snaps[:] = [{"number": 3447, "check_runs": [{"name": TRACE_CHECK, "status": "IN_PROGRESS"}]}]
    look(stalled_at + timedelta(minutes=5))  # the engine pushed its fix and the checks run
    assert ("flow.unstalled", "red-ready-pr", "PR #3447") in [
        (e, p.get("rule"), p.get("subject")) for e, p in events
    ]


def test_trace_3483_with_the_gate_alone_the_hand_back_names_no_test() -> None:
    """The replay can fail: read the gate without its group and the empty test list comes back."""
    sent, payloads = _gate_handback(with_group=False)
    assert sent is not None
    assert "Failed tests" not in sent.review.body
    assert [p["tests"] for p in payloads] == [_gate_events()["ci.failed_again"]["payload"]["tests"]]


def test_a_failed_job_no_rule_requires_never_makes_a_red_run_alone() -> None:
    """A test group that failed while the gate passed is not a red required check (issue #3483)."""
    group = _gate_jobs(with_group=True)[1]
    assert (
        ci_handback.red_run(pr="3447", head_sha=str(group["head_sha"]), jobs=[group], in_progress=False)
        is None
    )


# Issue #3498: on 23 December PR #3390 failed again after its rerun and went back to its engine.
# red-ready-pr stalled at 17.55 UTC, and the sweep's early look rewrote "handed back" to "waits".
_HANDED_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_ready_after_handback.jsonl"
_HANDED_HEAD = "18dff5f73ba061947741bcc46416ecb74ac0c6b1"


def _handed_step(register: ready_on_ci_round.WaitingDrafts) -> CiHandback:
    """The loop's red-CI step on PR #3390's head, whose one rerun already failed again."""
    red = RedRun(pr="3390", check=TRACE_CHECK, run_id="9", head_sha=_HANDED_HEAD, log="", attempt="2")
    return CiHandback(
        source=lambda _issue: red,
        give_up=lambda _red: None,
        rerun=lambda _red: None,
        emit=red_pr_sweep.noting(lambda _event, _payload: None, register),
    )


def test_trace_3498_pr_3390_stays_handed_back_and_red_ready_pr_closes(tmp_path: Path) -> None:
    """Replay: the stall's early look keeps PR #3390's hand-back, and its engine's push closes the stall."""
    stall = json.loads(_HANDED_TRACE.read_text(encoding="utf-8"))
    assert (stall["payload"]["rule"], stall["payload"]["subject"]) == ("red-ready-pr", "PR #3390")
    register = ready_on_ci_round.WaitingDrafts(tmp_path / "waiting.json")
    register.hold_for_handback("3307", "3390")
    sent = _handed_step(register)(BoardIssue(external_id="GH-3307", title="", has_open_pr=True))
    assert sent is not None
    assert (sent.pr, sent.event) == ("3390", CI_EVENT)
    snaps: list[dict[str, object]] = [{**_trace_snapshot("3390"), "head_sha": _HANDED_HEAD}]
    events: list[tuple[str, dict[str, object]]] = []

    def look(now: datetime) -> None:
        stall_watch.tend(
            stall_watch.red_ready_prs(snaps), now, "pass", lambda e, p: events.append((e, p)), tmp_path / "s"
        )

    stalled_at = datetime.fromisoformat(stall["occurred_at"])
    for minute in range(0, 35, 5):
        look(stalled_at - timedelta(seconds=stall["payload"]["age_seconds"]) + timedelta(minutes=minute))
    opened = [p for e, p in events if e == "flow.stalled"]
    sweep = red_pr_sweep.RedPrSweep(
        source=lambda: [("3307", "3390")],
        emit=lambda _event, _payload: None,
        register=register,
        rerun=lambda _issue: False,  # the head was rerun already: no second rerun is asked
        stalls=lambda: opened,
    )
    sweep()  # the early look the open stall causes
    assert register.red_note("3390") == red_pr_sweep.HANDED_BACK
    assert red_pr_sweep.handed_back("3390", _HANDED_HEAD, register)
    snaps[:] = [{"number": 3390, "check_runs": [{"name": TRACE_CHECK, "status": "IN_PROGRESS"}]}]
    look(stalled_at + timedelta(minutes=5))  # the engine pushed its fix and the checks run
    assert ("flow.unstalled", "red-ready-pr", "PR #3390") in [
        (e, p.get("rule"), p.get("subject")) for e, p in events
    ]


def _restart_step(head: str) -> CiHandback:
    """A freshly started loop's red-CI step on PR #3390, red on ``head``, with no rerun wired."""
    red = RedRun(pr="3390", check=TRACE_CHECK, run_id=f"run-{head}", head_sha=head, log="")
    return CiHandback(source=lambda _issue: red, give_up=lambda _red: None)


@pytest.mark.xfail(strict=True, reason="issue #3498: hand-back turns are kept in memory only")
def test_a_restarted_loop_still_gives_up_after_the_turns_are_spent() -> None:
    """The loop restarts on every merged change; PR #3390's spent turns should outlive a restart."""
    issue = BoardIssue(external_id="GH-3307", title="", has_open_pr=True)
    before = _restart_step("a")
    first = before(issue)
    before.source = _restart_step("b").source
    second = before(issue)
    assert [s.event for s in (first, second) if s is not None] == [CI_EVENT, CI_EVENT]
    after = _restart_step("c")  # the loop restarted: a new step, as work.py builds it on start
    third = after(issue)
    assert third is not None
    assert third.event == GAVE_UP_EVENT


# Issue #3503: PR #3457 failed `checks (3.14)` again after its rerun on head f293f41e, and
# red-ready-pr stalled at 18.23 UTC. Its engine pushed head b3ae5abb at 18.24, whose checks
# were red again by 18.28. A pass that missed the four running minutes kept the old stall.
_NEW_HEAD_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_ready_new_head.jsonl"
_OLD_HEAD, _NEW_HEAD = "f293f41e125b86e18788e3f6ef8b3bad4d21f229", "b3ae5abb0699faed55177a9a203dcd48cf51ea3c"


def _red_on(head: str) -> list[dict[str, object]]:
    """PR #3457 as the merge pass saw it: ready, red on ``head``."""
    return [{**_trace_snapshot("3457"), "head_sha": head}]


def test_trace_3503_a_new_red_head_closes_pr_3457s_stall_and_waits_afresh(tmp_path: Path) -> None:
    """Replay: a new red head closes the old head's stall, and the new red waits its own limit."""
    stall = json.loads(_NEW_HEAD_TRACE.read_text(encoding="utf-8"))
    assert (stall["payload"]["rule"], stall["payload"]["subject"]) == ("red-ready-pr", "PR #3457")
    stalled_at = datetime.fromisoformat(stall["occurred_at"])
    events: list[tuple[str, dict[str, object]]] = []

    def look(head: str, now: datetime) -> None:
        broken = stall_watch.red_ready_prs(_red_on(head))
        stall_watch.tend(broken, now, "pass", lambda e, p: events.append((e, p)), tmp_path / "s")

    red_since = stalled_at - timedelta(seconds=stall["payload"]["age_seconds"])
    for minute in range(0, 40, 5):
        look(_OLD_HEAD, red_since + timedelta(minutes=minute))
    assert [p["subject"] for e, p in events if e == "flow.stalled"] == ["PR #3457"]
    look(_NEW_HEAD, stalled_at + timedelta(minutes=6))  # no pass saw the new head's checks run
    seen = [(e, p.get("subject")) for e, p in events]
    assert seen[-1] == ("flow.unstalled", "PR #3457")
    look(_NEW_HEAD, stalled_at + timedelta(minutes=20))
    assert [e for e, _p in events].count("flow.stalled") == 1  # the new red is not yet 30 minutes old
    look(_NEW_HEAD, stalled_at + timedelta(minutes=37))
    assert [e for e, _p in events].count("flow.stalled") == 2


# Issue #3516: on 23 December ready PR #3494 (issue #3412) failed `checks (3.14)` again after its
# rerun, and went back to its engine at 18.46 UTC. Another delivery held its files, so no lane took
# it; the next look met the same red run, answered nothing, and the release was dropped.
_DROPPED_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_ready_release_dropped.jsonl"
_DROPPED_HEAD = "c28999c950e8622c62b24ae6cf77531d6061e08e"


def _ready_3412() -> BoardIssue:
    """Issue #3412 as the board shows it: its PR #3494 is open and ready."""
    return BoardIssue(external_id="3412", title="", has_open_pr=True, has_ready_pr=True)


def test_trace_3516_pr_3494_stays_released_until_a_lane_takes_it(tmp_path: Path) -> None:
    """Replay: PR #3494's hand-back outlives the looks while its files are held, and the stall closes."""
    stall = json.loads(_DROPPED_TRACE.read_text(encoding="utf-8"))
    assert (stall["payload"]["rule"], stall["payload"]["subject"]) == ("red-ready-pr", "PR #3494")
    red = RedRun(
        pr="3494", check=TRACE_CHECK, run_id="51406760069", head_sha=_DROPPED_HEAD, log="", attempt="2"
    )
    step = CiHandback(source=lambda _issue: red, give_up=lambda _red: None, rerun=lambda _red: None)
    retry = ReviewRetry(source=review_or_ci(lambda _issue: None, step))
    events: list[tuple[str, dict[str, object]]] = []
    for _look in range(3):  # 18.46, 18.47 and 18.48 UTC: the expected files stay held, no lane picks it
        board = retry.reopen(
            [_ready_3412()], started=set(), running=[], emit=lambda t, p: events.append((t, p))
        )
        assert not board[0].has_open_pr, "the hand-back was dropped before a lane took it"
    assert [kind for kind, _ in events] == [CI_EVENT]
    watched: list[tuple[str, dict[str, object]]] = []
    red_since = datetime.fromisoformat(stall["occurred_at"]) - timedelta(
        seconds=stall["payload"]["age_seconds"]
    )
    snaps: list[dict[str, object]] = [{**_trace_snapshot("3494"), "head_sha": _DROPPED_HEAD}]
    for minute in (0, 33, 40):  # the stall opens; then the engine, picked at last, pushes and checks run
        stall_watch.tend(
            stall_watch.red_ready_prs(snaps),
            red_since + timedelta(minutes=minute),
            "pass",
            lambda e, p: watched.append((e, p)),
            tmp_path / "s",
        )
        snaps[:] = [] if minute else snaps
    assert [(e, p["subject"]) for e, p in watched] == [
        ("flow.stalled", "PR #3494"),
        ("flow.unstalled", "PR #3494"),
    ]


# Issue #3556: PR #3345 (issue #3303) was red from 21.33 UTC on 23 December while the loop was
# down. Its rerun failed again and it went back to its engine at 00.17 UTC, yet red-ready-pr
# named it at 00.26 with the old age, before any lane could take the hand-back.
_LATE_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_ready_handed_back_late.jsonl"


def _late_events() -> dict[str, dict[str, Any]]:
    """The trace's hand-back and stall, by event type."""
    events = map(json.loads, _LATE_TRACE.read_text(encoding="utf-8").splitlines())
    return {event["event_type"]: event for event in events}


def test_trace_3556_a_hand_back_starts_pr_3345s_red_wait_afresh(tmp_path: Path) -> None:
    """Replay: PR #3345 goes back to its engine, so the watch waits anew and names it only later."""
    trace = _late_events()
    stall, failed = trace["flow.stalled"], trace["ci.failed_again"]["payload"]
    assert (stall["payload"]["rule"], stall["payload"]["subject"]) == ("red-ready-pr", "PR #3345")
    stalled_at = datetime.fromisoformat(stall["occurred_at"])
    handed_at = datetime.fromisoformat(trace["ci.failed_again"]["occurred_at"])
    red = RedRun(pr="3345", check=TRACE_CHECK, run_id=failed["run_id"], head_sha=failed["head_sha"])
    step = CiHandback(
        source=lambda _issue: replace(red, attempt=failed["attempt"]),
        give_up=lambda _red: None,
        rerun=lambda _red: None,
        emit=red_pr_sweep.noting(lambda _event, _payload: None),
    )
    snaps = [{**_trace_snapshot("3345"), "head_sha": failed["head_sha"]}]
    events: list[tuple[str, dict[str, object]]] = []

    def look(now: datetime) -> None:
        broken = stall_watch.red_ready_prs(snaps)
        stall_watch.tend(broken, now, "pass", lambda e, p: events.append((e, p)), tmp_path / "s")

    red_since = stalled_at - timedelta(seconds=stall["payload"]["age_seconds"])
    look(red_since)
    look(red_since + timedelta(minutes=20))  # the loop goes down at 21.30 UTC; nothing looks for hours
    sent = step(BoardIssue(external_id="GH-3303", title="", has_open_pr=True))  # 00.17 UTC
    assert sent is not None
    assert (sent.pr, sent.event) == ("3345", CI_EVENT)
    look(handed_at)
    look(stalled_at)  # 00.26 UTC: nine minutes after the hand-back, no stall
    assert [e for e, _p in events if e == "flow.stalled"] == []
    look(handed_at + stall_watch.RED_READY_PR_LIMIT)  # no lane took it for 30 minutes: now it is one
    assert [(e, p["subject"]) for e, p in events if e == "flow.stalled"] == [("flow.stalled", "PR #3345")]


# Issue #4529: on 25 December PR #4365 (issue #4329) failed the aggregate gate
# `checks (3.14)`, whose log names no test, and sat ready and red for 38
# minutes. The head's first rerun was asked, but the run was then marked
# handled, so the next look with the same run (an aggregate gate's rerun moves
# no run or attempt) handed nothing back and red-ready-pr stayed broken.
_AGGREGATE_LOG = (
    "the sorting of the changed files, a test group, the group planner, a module's "
    "tests or a contract test failed or was cancelled; this aggregate gate is red so "
    "the change cannot merge\nProcess completed with exit code 1.\n"
)
_AGGREGATE_HEAD = "112e75254310613828428a30b5c061354d589721"


def test_trace_4529_the_look_after_a_rerun_hands_pr_4365_back_and_relieves_the_stall(
    tmp_path: Path,
) -> None:
    """Replay: the next look with the same red run hands PR #4365 back, so red-ready-pr is relieved."""
    events: list[tuple[str, dict[str, object]]] = []

    def red(_issue: BoardIssue) -> RedRun:
        # Every look meets the same aggregate-gate run: rerunning it changes no run or attempt.
        return RedRun(pr="4365", check=TRACE_CHECK, run_id="r1", head_sha=_AGGREGATE_HEAD, log=_AGGREGATE_LOG)

    step = CiHandback(
        source=red,
        give_up=lambda _red: None,
        rerun=lambda _red: None,
        emit=red_pr_sweep.noting(lambda _event, _payload: None),
    )
    issue = BoardIssue(external_id="GH-4329", title="", has_open_pr=True)
    snaps = [
        {
            "number": 4365,
            "head_sha": _AGGREGATE_HEAD,
            "draft": False,
            "check_runs": [{"name": TRACE_CHECK, "status": "COMPLETED", "conclusion": "FAILURE"}],
        }
    ]
    red_since = datetime(2026, 12, 25, 23, 0, tzinfo=UTC)

    def look(now: datetime) -> None:
        stall_watch.tend(
            stall_watch.red_ready_prs(snaps), now, "pass", lambda e, p: events.append((e, p)), tmp_path / "s"
        )

    # Red and ready from 23:00 UTC; the loop's red-CI step looks twice with the same run.
    look(red_since)
    assert step(issue) is None  # the first look asks the head's one rerun
    sent = step(issue)  # the next look, the same run, has a free lane: it hands the run back
    assert sent is not None
    assert (sent.pr, sent.event) == ("4365", CI_EVENT)
    assert red_pr_sweep.handed_back("4365", _AGGREGATE_HEAD)  # the pass sees it handed back, not red-ready
    # The hand-back reset the wait: the old 38-minute red is not yet a stall.
    look(red_since + timedelta(minutes=38))
    assert [e for e, _p in events if e == "flow.stalled"] == []
    # No lane took it for 30 minutes after the hand-back: now it is one.
    look(red_since + timedelta(minutes=68))
    assert [(e, p["subject"]) for e, p in events if e == "flow.stalled"] == [("flow.stalled", "PR #4365")]
