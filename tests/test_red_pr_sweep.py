"""The loop hands back every red delivery PR, even one it never saw turn red (issue #1493)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from dev_org.adapters.gateway.github_ci_handback import red_prs_on, red_run_source, rerun_on
from dev_org.core.merge.ci import ci_handback, red_pr_sweep
from dev_org.core.merge.ci.ci_handback import CI_EVENT, CiHandback, holding_red_drafts
from dev_org.core.merge.ci.red_pr_sweep import (
    FAILED_AGAIN,
    HANDED_BACK,
    SWEPT_EVENT,
    WAITING_RERUN,
    RedPrSweep,
    noting,
)
from dev_org.core.merge.drafts.ready_on_ci_round import WAITING, WaitingDrafts, with_ready_on_ci
from dev_org.core.merge.steps.merge import MergePolicy, MergeService, PullRequest
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring import merge_step as loop_merge_step

if TYPE_CHECKING:
    import pytest

    from dev_org.adapters.gateway.github import GitHubAdapter


class _FakeGitHub:
    """Open PR #1474 on issue #1458 is red on its head; PR #1476 is partial; PR #9 is a person's."""

    def __init__(self) -> None:
        self.attempt = 1
        self.reruns: list[str] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return [
            {"number": "1474", "branch": "devorg/1458-fix-it", "head_sha": "abc123", "labels": []},
            {"number": "1476", "branch": "devorg/1440-other", "head_sha": "def456", "labels": ["partial"]},
            {"number": "9", "branch": "someone/feature", "head_sha": "999", "labels": []},
        ]

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        heads = {"1474": "abc123", "1476": "def456", "9": "999"}
        return [
            {
                "name": "test",
                "run_id": "77",
                "head_sha": heads[pr],
                "run_attempt": str(self.attempt),
                "log": "FAILED tests/test_x.py::test_y - boom",
            }
        ]

    def checks_in_progress(self, *, pr: str) -> bool:
        return pr == "running"

    def rerun_failed_jobs(self, *, run_id: str) -> None:
        self.reruns.append(run_id)
        self.attempt += 1

    def main_failed_tests(self) -> list[str]:
        return []

    def mark_pr_draft(self, pr: str) -> None:
        self.reruns.append(f"draft {pr}")

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.reruns.append(f"label {external_id} {label}")

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.reruns.append(f"comment {external_id} {body}")


def _issue(number: str, *, has_open_pr: bool = False) -> BoardIssue:
    return BoardIssue(external_id=f"GH-{number}", title="t", has_open_pr=has_open_pr)


def test_a_red_draft_the_loop_never_saw_is_handed_back(tmp_path: Path) -> None:
    """AC1: on start the sweep holds a red draft unknown to the loop, and the step hands it back."""
    github = _FakeGitHub()
    register = WaitingDrafts(tmp_path / "waiting.json")
    events: list[tuple[str, dict[str, object]]] = []

    def emit(name: str, payload: dict[str, object]) -> None:
        events.append((name, payload))

    sweep = RedPrSweep(red_prs_on(lambda: github), emit, register, clock=lambda: 0.0)
    step = with_ready_on_ci(lambda: "merged", lambda: github, emit, register, sweep=sweep)

    assert step() == "merged"
    assert register.handback_issues() == frozenset({"1458"})
    assert (SWEPT_EVENT, {"issue": "1458", "pr": "1474"}) in events

    # The loop's board, which lost the open PR, now holds the issue for the step.
    board = holding_red_drafts(lambda: [_issue("1458")], register.handback_issues)()
    red_ci = CiHandback(
        source=red_run_source(lambda: github),
        give_up=lambda _red: None,
        rerun=rerun_on(lambda: github),
        emit=noting(emit, register),
    )

    assert red_ci(board[0]) is None  # one rerun first
    assert github.reruns == ["77"]
    assert register.red_note("1474") == WAITING_RERUN
    sent = red_ci(board[0])  # the rerun is red again: the log goes to the engine
    assert sent is not None
    assert sent.event == CI_EVENT
    assert sent.pr == "1474"
    assert "test_x.py::test_y" in sent.review.body
    assert register.red_note("1474") == HANDED_BACK


def test_the_sweep_looks_on_start_and_then_once_an_hour(tmp_path: Path) -> None:
    """AC1: a second look inside the hour does nothing; the next hour looks again."""
    now = [0.0]
    calls: list[int] = []

    def source() -> list[tuple[str, str]]:
        calls.append(1)
        return []

    sweep = RedPrSweep(source, lambda *_: None, WaitingDrafts(tmp_path / "w.json"), clock=lambda: now[0])
    sweep()
    now[0] = 1800.0
    sweep()
    now[0] = 3600.0
    sweep()

    assert len(calls) == 2


def test_a_partial_or_foreign_pr_is_not_swept() -> None:
    """A partial PR spent its turns and a person's PR is not dev-org's to hand back."""
    assert red_prs_on(_FakeGitHub)() == [("1458", "1474")]


def test_a_failing_source_waits_for_the_next_look(tmp_path: Path) -> None:
    """A missing GitHub key does not stop the merge step; the failure goes to the trace."""
    events: list[str] = []

    def source() -> list[tuple[str, str]]:
        msg = "the GitHub App id or key is missing"
        raise RuntimeError(msg)

    sweep = RedPrSweep(source, lambda name, _: events.append(name), WaitingDrafts(tmp_path / "w.json"))

    assert sweep() == []
    assert events == ["ci.red_sweep_failed"]


def _live_draft() -> PullRequest:
    now = datetime(2026, 12, 18, 3, 0, tzinfo=UTC)
    return PullRequest(
        number="1474",
        branch="devorg/1458-fix-it",
        draft=True,
        partial=True,
        updated_at=(now - timedelta(minutes=10)).isoformat(),
    )


class _ReleasingGateway:
    def list_open_prs(self) -> list[dict[str, object]]:
        return []

    def release_partial_pr(self, **_: str) -> str:
        return "partial/tag"


def _merge_service() -> MergeService:
    now = datetime(2026, 12, 18, 3, 0, tzinfo=UTC)
    return MergeService(
        gateway=_ReleasingGateway(),  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False, stale_draft_bound_s=3600),
        shadow_rounds=0,
        now=lambda: now,
    )


def test_the_merge_pass_names_a_red_pr_instead_of_leaving_it_for_its_delivery() -> None:
    """AC2: the pass says "red CI, waiting for its rerun", then "red CI, handed back"."""
    service = _merge_service()
    assert "left for its delivery" in service.evaluate(_live_draft()).reason

    WAITING.note_red("1474", WAITING_RERUN)
    assert service.evaluate(_live_draft()).reason == "red CI, waiting for its rerun"

    WAITING.note_red("1474", HANDED_BACK)
    assert service.evaluate(_live_draft()).reason == "red CI, handed back"

    WAITING.release_handback("1474")
    assert "left for its delivery" in service.evaluate(_live_draft()).reason


# PR #3067 of 22 December (issue #3078): red for 20 minutes while every lane was busy.
_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_waits_for_a_lane.jsonl"
_STALL: dict[str, Any] = json.loads(_TRACE.read_text(encoding="utf-8").splitlines()[-1])
_STALLED_AT = datetime.fromisoformat(_STALL["occurred_at"])
_RED_AT = _STALLED_AT - timedelta(seconds=_STALL["payload"]["age_seconds"])


class _BusyLanesGitHub(_FakeGitHub):
    """PR #3067 is green until ``red`` is set; a rerun leaves its checks running."""

    red = False

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": "3067", "branch": "devorg/2964-rebuild", "head_sha": "21d78a", "labels": []}]

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        job: dict[str, object] = {
            "name": "checks (3.14)",
            "run_id": "51",
            "head_sha": "21d78a",
            "run_attempt": "1",
            "log": "",
        }
        return [job] if self.red and pr == "3067" else []

    def checks_in_progress(self, *, pr: str) -> bool:
        return pr == "3067" and bool(self.reruns)

    def main_failed_logs(self) -> list[str]:
        return []

    def matching_main_run(self, *, pr: str) -> str:
        del pr
        return ""

    def snapshot(self) -> dict[str, object]:
        """The pull request as the merge pass reads it; running checks give no verdict."""
        verdict = {"checks": "FAILURE"} if self.red and not self.reruns else {}
        return {"number": "3067", "auto_merge_armed": True, **verdict}


def _replayed(
    github: _BusyLanesGitHub, monkeypatch: pytest.MonkeyPatch
) -> list[tuple[str, dict[str, object]]]:
    """The work loop's own sweep and stall watch at the trace's times, with no lane ever free."""
    monkeypatch.setattr(loop_merge_step, "RERUN_HEADS", set())
    events: list[tuple[str, dict[str, object]]] = []

    def emit(name: str, payload: dict[str, object]) -> None:
        events.append((name, payload))

    sweep = loop_merge_step.loop_red_sweep(lambda: cast("GitHubAdapter", github), emit)
    sweep()  # the look on start finds nothing red, so the next plain look is an hour away
    github.red = True
    now = _RED_AT
    while now < _STALLED_AT + timedelta(minutes=2):
        sweep()
        stall_watch.watch_pass([github.snapshot()], "replayed", emit, now)
        now += timedelta(minutes=2)
    return events


def test_the_replayed_trace_no_longer_breaks_red_not_handed_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """PR #3067 gets its rerun from the merge step, so the rule never reaches its limit."""
    assert (_STALL["payload"]["rule"], _STALL["payload"]["subject"]) == ("red-not-handed-back", "PR #3067")
    github = _BusyLanesGitHub()
    events = _replayed(github, monkeypatch)
    assert github.reruns == ["51"]
    assert [name for name, _ in events] == [SWEPT_EVENT, "ci.rerun"]


def test_without_the_early_rerun_the_replayed_trace_still_stalls(monkeypatch: pytest.MonkeyPatch) -> None:
    """The replay itself can stall: take the rerun away and the recorded stall comes back."""
    monkeypatch.setattr(loop_merge_step, "first_rerun_on", lambda _board, _emit: lambda _issue: False)
    events = _replayed(_BusyLanesGitHub(), monkeypatch)
    stalls = [payload for name, payload in events if name == "flow.stalled"]
    assert [(p["rule"], p["subject"]) for p in stalls] == [("red-not-handed-back", "PR #3067")]


def test_the_loops_step_does_not_repeat_the_sweeps_rerun() -> None:
    """A head the merge step reran goes straight to the engine when it is red again."""
    github = _FakeGitHub()
    heads: set[tuple[str, str]] = set()
    early, full = (
        CiHandback(
            source=red_run_source(lambda: github),
            give_up=lambda _red: None,
            rerun=rerun_on(lambda: github),
            rerun_heads=heads,
        )
        for _ in range(2)
    )
    issue = _issue("1458", has_open_pr=True)
    assert early.rerun_first(issue) is True
    assert early.rerun_first(issue) is False
    assert full(issue) is not None
    assert github.reruns == ["77"]


def test_a_refused_early_rerun_is_left_for_the_loop(tmp_path: Path) -> None:
    """GitHub refusing the rerun stops nothing: the pull request stays held for the loop's step."""
    events: list[str] = []

    def refuse(_issue: str) -> None:
        raise RuntimeError

    register = WaitingDrafts(tmp_path / "w.json")
    sweep = RedPrSweep(
        lambda: [("1458", "1474")], lambda name, _: events.append(name), register, rerun=refuse
    )
    assert sweep() == [("1458", "1474")]
    assert register.handback_issues() == frozenset({"1458"})
    assert events == [SWEPT_EVENT, "ci.red_sweep_failed"]


# PR #3333 of 23 December (issue #3343): rerun once, then the loop restarted and forgot it.
_RESTART_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_rerun_forgotten_on_restart.jsonl"
_RESTART_STALL: dict[str, Any] = json.loads(_RESTART_TRACE.read_text(encoding="utf-8").splitlines()[-1])


class _RestartedGitHub(_FakeGitHub):
    """Ready PR #3333 on issue #3296 fails ``checks (3.14)`` on every attempt of one head."""

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": "3333", "branch": "devorg/3296-architecture", "head_sha": "255fb2", "labels": []}]

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        job = {"name": "checks (3.14)", "run_id": "51304725910", "head_sha": "255fb2", "log": ""}
        return [{**job, "run_attempt": str(self.attempt)}]

    def main_failed_logs(self) -> list[str]:
        return []

    def matching_main_run(self, *, pr: str) -> str:
        del pr
        return ""


def _after_restart(github: _RestartedGitHub, monkeypatch: pytest.MonkeyPatch) -> tuple[list[str], object]:
    """The sweep reruns PR #3333, the loop restarts, then a lane frees and the loop's step asks."""
    events: list[str] = []

    def emit(name: str, _payload: dict[str, object]) -> None:
        events.append(name)

    monkeypatch.setattr(loop_merge_step, "RERUN_HEADS", set())
    loop_merge_step.loop_red_sweep(lambda: cast("GitHubAdapter", github), emit)()
    WAITING.release_handback("3333")  # the restarted loop's sweep holds the pull request afresh
    heads: set[tuple[str, str]] = set()
    monkeypatch.setattr(loop_merge_step, "RERUN_HEADS", heads)  # the restart forgets the rerun
    loop_merge_step.loop_red_sweep(lambda: cast("GitHubAdapter", github), emit)()
    step = CiHandback(
        source=red_run_source(lambda: github),
        give_up=lambda _red: None,
        rerun=rerun_on(lambda: github),
        emit=emit,
        rerun_heads=heads,
    )
    return events, step(_issue("3296", has_open_pr=True))


def test_the_replayed_restart_hands_pr_3333_back_instead_of_rerunning_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A head rerun before the restart goes to its engine at the first free lane, rerun only once."""
    assert (_RESTART_STALL["payload"]["rule"], _RESTART_STALL["payload"]["subject"]) == (
        "red-not-handed-back",
        "PR #3333",
    )
    github = _RestartedGitHub()
    events, sent = _after_restart(github, monkeypatch)
    assert github.reruns == ["51304725910"]
    assert events.count("ci.rerun") == 1
    assert "ci.failed_again" in events
    assert sent is not None
    assert getattr(sent, "event", None) == CI_EVENT


def test_without_the_attempt_the_restart_reruns_pr_3333_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    """The replay can fail: ignore the run's attempt and the recorded second rerun of 10:45 comes back."""
    monkeypatch.setattr(ci_handback, "rerun_attempt", lambda _red: False)
    github = _RestartedGitHub()
    _events, sent = _after_restart(github, monkeypatch)
    assert github.reruns == ["51304725910", "51304725910"]
    assert sent is not None  # the second rerun is red too, and only then goes back


# PR #3390 of 23 December (issue #3429): held since its first red run, red again on a new head.
_AGAIN_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_held_again_on_a_new_head.jsonl"
_AGAIN_STALL: dict[str, Any] = json.loads(_AGAIN_TRACE.read_text(encoding="utf-8").splitlines()[-1])
_AGAIN_AT = datetime.fromisoformat(_AGAIN_STALL["occurred_at"])
_AGAIN_RED_AT = _AGAIN_AT - timedelta(seconds=_AGAIN_STALL["payload"]["age_seconds"])


class _RedAgainGitHub(_BusyLanesGitHub):
    """Ready PR #3390 on issue #3307 fails ``checks (3.14)`` on its new head until a rerun runs."""

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": "3390", "branch": "devorg/3307-a-pr-body", "head_sha": "ff5585", "labels": []}]

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        job = {"name": "checks (3.14)", "run_id": "51337619210", "head_sha": "ff5585", "run_attempt": "1"}
        return [{**job, "log": ""}] if self.red and pr == "3390" else []

    def checks_in_progress(self, *, pr: str) -> bool:
        return pr == "3390" and bool(self.reruns)

    def snapshot(self) -> dict[str, object]:
        verdict = {"checks": "FAILURE"} if self.red and not self.reruns else {}
        return {"number": "3390", "auto_merge_armed": True, **verdict}


def _replayed_again(
    github: _RedAgainGitHub, monkeypatch: pytest.MonkeyPatch
) -> list[tuple[str, dict[str, object]]]:
    """The loop's sweep and stall watch from the new head's red run, issue #3307 still held."""
    monkeypatch.setattr(loop_merge_step, "RERUN_HEADS", set())
    WAITING.hold_for_handback("3307", "3390")  # held at 12:10 and never let go after it went green
    events: list[tuple[str, dict[str, object]]] = []

    def emit(name: str, payload: dict[str, object]) -> None:
        events.append((name, payload))

    sweep = loop_merge_step.loop_red_sweep(lambda: cast("GitHubAdapter", github), emit)
    sweep()
    github.red = True
    now = _AGAIN_RED_AT
    while now < _AGAIN_AT + timedelta(minutes=2):
        sweep()
        stall_watch.watch_pass([github.snapshot()], "replayed", emit, now)
        now += timedelta(minutes=2)
    WAITING.release_handback("3390")
    return events


def test_the_replayed_trace_reruns_pr_3390_although_its_issue_was_held(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC1: the watch names PR #3390 red, the sweep asks its rerun at once, and no stall opens."""
    assert (_AGAIN_STALL["payload"]["rule"], _AGAIN_STALL["payload"]["subject"]) == (
        "red-not-handed-back",
        "PR #3390",
    )
    github = _RedAgainGitHub()
    events = _replayed_again(github, monkeypatch)
    assert github.reruns == ["51337619210"]
    assert [name for name, _ in events] == ["ci.rerun"]


def test_without_the_held_rerun_the_replayed_trace_stalls_pr_3390(monkeypatch: pytest.MonkeyPatch) -> None:
    """The replay can fail: pass a held PR by as before and the recorded stall comes back."""
    monkeypatch.setattr(RedPrSweep, "_red_again", lambda *_args: None)
    events = _replayed_again(_RedAgainGitHub(), monkeypatch)
    stalls = [payload for name, payload in events if name == "flow.stalled"]
    assert [(p["rule"], p["subject"]) for p in stalls] == [("red-not-handed-back", "PR #3390")]


def test_a_held_pr_whose_rerun_failed_again_is_not_said_to_wait_for_one(tmp_path: Path) -> None:
    """PR #3398's head was rerun three times: the early look asks none, and says so (issue #3449)."""
    register = WaitingDrafts(tmp_path / "w.json")
    register.hold_for_handback("3213", "3398")
    stalls = [{"rule": "red-ready-pr", "subject": "PR #3398"}]
    for asked, note in ((False, FAILED_AGAIN), (True, WAITING_RERUN)):
        RedPrSweep(
            lambda: [("3213", "3398")],
            lambda *_: None,
            register,
            rerun={True: lambda _issue: True, False: lambda _issue: False}[asked],
            stalls=lambda: stalls,
        )()
        assert register.red_note("3398") == note


# PR #3427 of 23 December (issue #3450): handed back at 14:16, its engine waited for a lane until 14:39.
_BACK_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_handed_back_waits_for_a_lane.jsonl"
_BACK_EVENTS: list[dict[str, Any]] = [json.loads(line) for line in _BACK_TRACE.read_text().splitlines()]
_BACK_STALL = _BACK_EVENTS[-1]
_BACK_AT = datetime.fromisoformat(_BACK_STALL["occurred_at"])
_BACK_RED_AT = _BACK_AT - timedelta(seconds=_BACK_STALL["payload"]["age_seconds"])


def _replayed_handback(head: str) -> list[tuple[str, dict[str, object]]]:
    """The loop's red-CI trace through ``noting``, then the stall watch on ready PR #3427 still red."""
    events: list[tuple[str, dict[str, object]]] = []

    def emit(name: str, payload: dict[str, object]) -> None:
        events.append((name, payload))

    loop_emit = noting(emit)
    for event in _BACK_EVENTS[:-1]:
        loop_emit(event["event_type"], event["payload"])
    snapshot = {"number": "3427", "checks": "FAILURE", "head_sha": head, "auto_merge_armed": True}
    now = _BACK_RED_AT
    while now < _BACK_AT + timedelta(minutes=2):
        stall_watch.watch_pass([snapshot], "replayed", emit, now)
        now += timedelta(minutes=2)
    return events


def test_the_replayed_trace_leaves_pr_3427_alone_once_handed_back() -> None:
    """AC1: PR #3427 already went back to its engine, so the rule holds while the engine waits for a lane."""
    assert (_BACK_STALL["payload"]["rule"], _BACK_STALL["payload"]["subject"]) == (
        "red-not-handed-back",
        "PR #3427",
    )
    head = str(_BACK_EVENTS[0]["payload"]["head_sha"])
    events = _replayed_handback(head)
    assert [name for name, _ in events] == ["ci.failed_again", "ci.handback"]
    assert WAITING.red_note("3427") == HANDED_BACK


def test_a_new_red_head_after_the_handback_still_stalls() -> None:
    """The replay can fail: a head the engine never got back is named as before."""
    events = _replayed_handback("a-new-head")
    stalls = [payload for name, payload in events if name == "flow.stalled"]
    assert [(p["rule"], p["subject"]) for p in stalls] == [("red-not-handed-back", "PR #3427")]


def test_without_the_handback_check_pr_3427_stalls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Take the check away and the recorded stall of 14:40 comes back."""
    monkeypatch.setattr(red_pr_sweep, "handed_back", lambda *_args: False)
    events = _replayed_handback(str(_BACK_EVENTS[0]["payload"]["head_sha"]))
    stalls = [payload for name, payload in events if name == "flow.stalled"]
    assert [(p["rule"], p["subject"]) for p in stalls] == [("red-not-handed-back", "PR #3427")]


# PR #3447 of 23 December (issue #3482): handed back at 16:19 by a loop that kept no head, stalled at 16:37.
_OLD_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_handed_back_before_heads_were_kept.jsonl"
_OLD_EVENTS: list[dict[str, Any]] = [json.loads(line) for line in _OLD_TRACE.read_text().splitlines()]
_OLD_STALL = _OLD_EVENTS[-1]
_OLD_AT = datetime.fromisoformat(_OLD_STALL["occurred_at"])
_OLD_RED_AT = _OLD_AT - timedelta(seconds=_OLD_STALL["payload"]["age_seconds"])
_OLD_HEAD = str(_OLD_EVENTS[2]["payload"]["head_sha"])


def _replayed_old_handback(head: str) -> list[tuple[str, dict[str, object]]]:
    """The hand-back as the older loop noted it, then the restarted stall watch on red PR #3447."""
    events: list[tuple[str, dict[str, object]]] = []

    def emit(name: str, payload: dict[str, object]) -> None:
        events.append((name, payload))

    for event in _OLD_EVENTS:
        if event["event_type"] == ci_handback.FAILED_AGAIN_EVENT:
            WAITING.note_red(str(event["payload"]["pr"]), HANDED_BACK)  # the older loop kept no head
    snapshot = {"number": "3447", "checks": "FAILURE", "head_sha": head, "auto_merge_armed": False}
    now = _OLD_RED_AT
    while now < _OLD_AT + timedelta(minutes=2):
        stall_watch.watch_pass([snapshot], "replayed", emit, now)
        now += timedelta(minutes=2)
    return [(name, p) for name, p in events if p.get("rule") == stall_watch.RED_NOT_HANDED_BACK]


def test_the_replayed_trace_leaves_pr_3447_alone_once_handed_back_without_a_head() -> None:
    """AC1: PR #3447 went back at 16:19 before heads were kept, so the rule holds instead of stalling."""
    assert (_OLD_STALL["payload"]["rule"], _OLD_STALL["payload"]["subject"]) == (
        "red-not-handed-back",
        "PR #3447",
    )
    assert _replayed_old_handback(_OLD_HEAD) == []
    assert red_pr_sweep.handed_back("3447", _OLD_HEAD)


def test_a_head_kept_for_another_commit_still_stalls_pr_3447() -> None:
    """The replay can fail: a hand-back kept for an older head does not cover the red one."""
    WAITING.note_red("3447@head", "an-older-head")
    stalls = [p for name, p in _replayed_old_handback(_OLD_HEAD) if name == "flow.stalled"]
    assert [p["subject"] for p in stalls] == ["PR #3447"]


def test_with_the_head_required_the_stall_of_16_37_comes_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """Take the relief away and the watch files the stall the trace recorded."""
    monkeypatch.setattr(red_pr_sweep, "handed_back", lambda *_args: False)
    stalls = [p for name, p in _replayed_old_handback(_OLD_HEAD) if name == "flow.stalled"]
    assert [p["subject"] for p in stalls] == ["PR #3447"]


# PR #3494 of 23 December (issue #3501): handed back at 17:40, swept afresh at 17:49, stalled at 18:16.
_SWEPT_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_swept_after_handback.jsonl"
_SWEPT_EVENTS: list[dict[str, Any]] = [json.loads(line) for line in _SWEPT_TRACE.read_text().splitlines()]
_SWEPT_STALL = _SWEPT_EVENTS[-1]
_SWEPT_AT = datetime.fromisoformat(_SWEPT_STALL["occurred_at"])
_SWEPT_HEAD = str(_SWEPT_EVENTS[0]["payload"]["head_sha"])


class _SweptAfterHandbackGitHub(_RestartedGitHub):
    """Ready PR #3494 on issue #3412 fails ``checks (3.14)`` on the second attempt of its one head."""

    def list_open_prs(self) -> list[dict[str, object]]:
        pr = {"number": "3494", "branch": "devorg/3412-give-commands", "head_sha": _SWEPT_HEAD}
        return [{**pr, "labels": []}]

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        job = {"name": "checks (3.14)", "run_id": "51394615610", "head_sha": _SWEPT_HEAD, "log": ""}
        return [{**job, "run_attempt": "2"}]


def _replayed_sweep_after_handback(
    github: _SweptAfterHandbackGitHub, monkeypatch: pytest.MonkeyPatch
) -> list[tuple[str, dict[str, object]]]:
    """The loop's hand-backs, the restarted loop's sweep at 17:49:49, then each merge pass to the stall."""
    monkeypatch.setattr(loop_merge_step, "RERUN_HEADS", set())
    events: list[tuple[str, dict[str, object]]] = []

    def emit(name: str, payload: dict[str, object]) -> None:
        events.append((name, payload))

    loop_emit, sweeps = noting(emit), []
    snapshot = {"number": "3494", "checks": "FAILURE", "head_sha": _SWEPT_HEAD, "auto_merge_armed": False}
    pending, now = list(_SWEPT_EVENTS[:-2]), datetime.fromisoformat(_SWEPT_EVENTS[0]["occurred_at"])
    while now < _SWEPT_AT + timedelta(minutes=2):
        while pending and datetime.fromisoformat(pending[0]["occurred_at"]) <= now:
            event = pending.pop(0)
            if event["event_type"] == SWEPT_EVENT:  # the loop restarted and its sweep looked on start
                sweeps.append(loop_merge_step.loop_red_sweep(lambda: cast("GitHubAdapter", github), emit))
            else:
                loop_emit(event["event_type"], event["payload"])
        for sweep in sweeps:
            sweep()
        stall_watch.watch_pass([snapshot], "replayed", emit, now)
        now += timedelta(minutes=2)
    return events


def test_the_replayed_trace_keeps_pr_3494_handed_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC1: the sweep holds PR #3494 afresh but keeps its hand-back, so red-not-handed-back never stalls."""
    assert (_SWEPT_STALL["payload"]["rule"], _SWEPT_STALL["payload"]["subject"]) == (
        "red-not-handed-back",
        "PR #3494",
    )
    github = _SweptAfterHandbackGitHub()
    events = _replayed_sweep_after_handback(github, monkeypatch)
    assert (SWEPT_EVENT, {"issue": "3412", "pr": "3494"}) in events
    assert github.reruns == []
    assert [p for name, p in events if p.get("rule") == stall_watch.RED_NOT_HANDED_BACK] == []
    assert WAITING.red_note("3494") == HANDED_BACK


def test_with_the_note_overwritten_the_stall_of_18_16_comes_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """The replay can fail: let the fresh hold note a rerun nobody asked and the recorded stall returns."""

    def overwrite(self: RedPrSweep, pr: str, *, asked: bool, otherwise: str) -> None:
        del asked, otherwise  # a failed-again note now counts as on its way back (issue #3975)
        self.register.note_red(pr, WAITING_RERUN)

    monkeypatch.setattr(RedPrSweep, "_note", overwrite)
    events = _replayed_sweep_after_handback(_SweptAfterHandbackGitHub(), monkeypatch)
    stalls = [p for name, p in events if name == "flow.stalled"]
    stalls = [p for p in stalls if p["rule"] == stall_watch.RED_NOT_HANDED_BACK]
    assert [p["subject"] for p in stalls] == ["PR #3494"]


_HELD_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_held_for_the_operator.jsonl"
_HELD_EVENTS: list[dict[str, Any]] = [json.loads(line) for line in _HELD_TRACE.read_text().splitlines()]
_HELD_STALL = _HELD_EVENTS[-1]


def _replayed_operator_hold(labels: list[object]) -> list[dict[str, object]]:
    """The stall watch at each recorded merge pass and the stall's own time, PR #3631 red throughout."""
    snapshot = {
        "number": "3631",
        "branch": "devorg/3431-a-pull-request-that-adds-a",
        "checks": "FAILURE",
        "head_sha": "held-head",
        "labels": labels,
    }
    events: list[dict[str, object]] = []
    red_since = datetime.fromisoformat(_HELD_STALL["occurred_at"]) - timedelta(seconds=1205)
    reason = str(_HELD_STALL["payload"]["reason"])
    for event in [{"occurred_at": red_since.isoformat()}, *_HELD_EVENTS]:
        now = datetime.fromisoformat(event["occurred_at"])
        stall_watch.watch_pass([snapshot], reason, lambda _name, payload: events.append(payload), now)
    return [p for p in events if p.get("rule") == stall_watch.RED_NOT_HANDED_BACK]


def test_the_replayed_trace_leaves_pr_3631_to_the_operator() -> None:
    """AC1: PR #3631 is red but held back with needs:human, so red-not-handed-back never stalls for it."""
    assert (_HELD_STALL["payload"]["rule"], _HELD_STALL["payload"]["subject"]) == (
        "red-not-handed-back",
        "PR #3631",
    )
    assert _replayed_operator_hold([{"name": "needs:human"}]) == []


def test_without_the_operators_hold_pr_3631_still_stalls() -> None:
    """The replay can fail: the same red PR with no hold is named after its 20 minutes, as recorded."""
    stalls = _replayed_operator_hold([])
    assert [(p["rule"], p["subject"]) for p in stalls] == [("red-not-handed-back", "PR #3631")]


_PERSONS_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_on_a_persons_branch.jsonl"
_PERSONS_STALL: dict[str, Any] = json.loads(_PERSONS_TRACE.read_text().splitlines()[-1])


def _replayed_persons_red(branch: str) -> list[dict[str, object]]:
    """The stall watch when PR #3926 turned red and at the stall's own time, 1312 seconds later."""
    snapshot = {"number": "3926", "branch": branch, "checks": "FAILURE", "head_sha": "rescue-head"}
    stalled_at = datetime.fromisoformat(_PERSONS_STALL["occurred_at"])
    events: list[dict[str, object]] = []
    reason = str(_PERSONS_STALL["payload"]["reason"])
    for now in (stalled_at - timedelta(seconds=1312), stalled_at):
        stall_watch.watch_pass([snapshot], reason, lambda _name, payload: events.append(payload), now)
    return [p for p in events if p.get("rule") == stall_watch.RED_NOT_HANDED_BACK]


def test_the_replayed_trace_leaves_pr_3926_to_its_author() -> None:
    """AC1: PR #3926 is red on a branch dev-org did not open, so red-not-handed-back never stalls for it."""
    assert (_PERSONS_STALL["payload"]["rule"], _PERSONS_STALL["payload"]["subject"]) == (
        "red-not-handed-back",
        "PR #3926",
    )
    assert _replayed_persons_red("rescue-3173") == []


def test_on_a_delivery_branch_pr_3926_still_stalls() -> None:
    """The replay can fail: the same red PR on dev-org's own branch is named after 20 minutes."""
    stalls = _replayed_persons_red("devorg/3173-small-rust-trial")
    assert [(p["rule"], p["subject"]) for p in stalls] == [("red-not-handed-back", "PR #3926")]


#: The merge passes of issue #3676's evidence: PR #3616 red and ready from 07:45:35 UTC on 24 December.
_RED_3616_PASSES = [
    "07:09:04", "07:09:47", "07:12:48", "07:32:48", "07:35:33", "07:39:29",
    "07:41:49", "07:45:35", "07:46:28", "07:48:29", "07:49:18", "07:56:17",
]  # fmt: skip
_RED_3616_SINCE = datetime(2026, 12, 24, 7, 45, 35, tzinfo=UTC)
#: The moment the flow diagnosis measured, 34 minutes after the PR turned red.
_RED_3616_FOUND = _RED_3616_SINCE + timedelta(minutes=34)


_Events = list[tuple[str, dict[str, object]]]


def _replayed_3616(*, green_at: datetime | None = None) -> tuple[list[str], _Events]:
    """The sweep at each recorded pass and at the finding, PR #3616 red from ``since`` until ``green_at``."""
    moments = [datetime.fromisoformat(f"2026-12-24T{at}+00:00") for at in _RED_3616_PASSES]
    now = {"at": moments[0]}
    drafted: list[str] = []
    events: _Events = []

    def red() -> list[tuple[str, str]]:
        still = green_at is None or now["at"] < green_at
        return [("3325", "3616")] if now["at"] >= _RED_3616_SINCE and still else []

    def clock() -> float:
        return now["at"].timestamp()

    sweep = RedPrSweep(
        red,
        lambda event, payload: events.append((event, payload)),
        register=WaitingDrafts(),
        clock=clock,
        # The stall watch names the PR red from its first red pass, as the loop wires it.
        stalls=lambda: [{"rule": "red-not-handed-back", "subject": f"PR #{pr}"} for _issue, pr in red()],
        draft=drafted.append,
    )
    for at in [*moments, _RED_3616_FOUND, _RED_3616_FOUND + timedelta(minutes=5)]:
        now["at"] = at
        sweep()
    return drafted, events


def test_the_replayed_evidence_drafts_pr_3616_once_past_the_limit() -> None:
    """AC1/AC2: PR #3616, red and ready past 30 minutes in issue #3676's evidence, is drafted once."""
    drafted, events = _replayed_3616()
    assert drafted == ["3616"]
    assert [p for e, p in events if e == red_pr_sweep.DRAFTED_EVENT] == [{"pr": "3616", "red_s": 34 * 60}]


def test_a_pull_request_green_inside_the_limit_is_not_drafted() -> None:
    """The replay can fail: PR #3616 green again ten minutes after it turned red is left ready."""
    drafted, _events = _replayed_3616(green_at=_RED_3616_SINCE + timedelta(minutes=10))
    assert drafted == []


def test_the_loops_sweep_drafts_over_its_github() -> None:
    """AC1: the loop's own sweep turns a pull request into a draft through GitHub (issue #3676)."""
    marked: list[str] = []

    class _Drafting:
        def list_open_prs(self) -> list[dict[str, object]]:
            return [{"number": "3616", "branch": "devorg/3325-x", "head_sha": "h"}]

        def checks_in_progress(self, *, pr: str) -> bool:
            del pr
            return False

        def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
            del pr
            return [{"name": "checks (3.14)", "head_sha": "h"}]

        def mark_pr_draft(self, pr: str) -> None:
            marked.append(pr)

    sweep = loop_merge_step.loop_red_sweep(lambda: cast("GitHubAdapter", _Drafting()), lambda _e, _p: None)
    assert sweep.draft is not None
    assert sweep.limit_s == 30 * 60
    sweep.draft("3616")
    assert marked == ["3616"]
