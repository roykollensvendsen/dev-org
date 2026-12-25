"""A rerun the sweep asked that fails again is noted as on its way back to its engine (issue #3975).

On 24 December PR #3952 turned red at 23:34 UTC. The sweep reran it at once;
the rerun failed at 23:38, and its hand-back then waited for a free lane. The
sweep had already seen the stall, so it never looked again, and the watch
named the PR red and not handed back at 23:57.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from dev_org.core import red_pr_sweep
from dev_org.core.ready_on_ci_round import WAITING
from dev_org.core.red_pr_sweep import FAILED_AGAIN, RedPrSweep
from dev_org.core.stall import watch as stall_watch
from dev_org.loop_wiring import merge_step as loop_merge_step

if TYPE_CHECKING:
    import pytest

    from dev_org.gateway.github import GitHubAdapter

_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_rerun_failed_again_unseen.jsonl"
_EVENTS: list[dict[str, Any]] = [json.loads(line) for line in _TRACE.read_text(encoding="utf-8").splitlines()]
_STALL = _EVENTS[-1]
_STALL_AT = datetime.fromisoformat(_STALL["occurred_at"])
_RED_AT = _STALL_AT - timedelta(seconds=_STALL["payload"]["age_seconds"])
#: How long the rerun of the failed shard ran, from GitHub's own run: attempt 2 ended at 23:38:05.
_RERUN_S = 230.0
_HEAD = "942021dd1068d9e1c3df96f7709aef19df382860"


class _RerunFailsGitHub:
    """Ready PR #3952 on issue #3941 fails ``checks (3.14)`` on both attempts of its one head."""

    def __init__(self, now: dict[str, datetime]) -> None:
        self.now = now
        self.reruns: list[datetime] = []
        self.drafted: list[str] = []

    def _running(self) -> bool:
        return any(self.now["at"] < at + timedelta(seconds=_RERUN_S) for at in self.reruns)

    def list_open_prs(self) -> list[dict[str, object]]:
        pr = {"number": "3952", "branch": "devorg/3941-a-command-that-adds-a-direct", "head_sha": _HEAD}
        return [{**pr, "labels": []}]

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        if pr != "3952" or self.now["at"] < _RED_AT or self._running():
            return []
        job = {"name": "checks (3.14)", "run_id": "51685918682", "head_sha": _HEAD, "log": ""}
        return [{**job, "run_attempt": str(1 + len(self.reruns))}]

    def checks_in_progress(self, *, pr: str) -> bool:
        return pr == "3952" and self._running()

    def rerun_failed_jobs(self, *, run_id: str) -> None:
        del run_id
        self.reruns.append(self.now["at"])

    def main_failed_logs(self) -> list[str]:
        return []

    def red_only_from_main(self, *, pr: str) -> bool:
        del pr
        return False

    def mark_pr_draft(self, pr: str) -> None:
        self.drafted.append(pr)

    def snapshot(self) -> dict[str, object]:
        """The merge pass's view: red from 23:34:19 without a break, as the stall's age of 1408 s shows."""
        verdict = {"checks": "FAILURE"} if self.now["at"] >= _RED_AT else {"checks": "PENDING"}
        return {"number": "3952", "head_sha": _HEAD, "auto_merge_armed": True, **verdict}


class _RerunPassesGitHub(_RerunFailsGitHub):
    """The same PR #3952, but its one rerun turns ``checks (3.14)`` green."""

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        return [] if self.reruns else super().failed_check_jobs(pr=pr)


def _replayed(
    monkeypatch: pytest.MonkeyPatch,
    fake: type[_RerunFailsGitHub] = _RerunFailsGitHub,
) -> tuple[_RerunFailsGitHub, list[tuple[str, dict[str, object]]]]:
    """The loop's sweep and the stall watch every two minutes, from the trace's first pass to the stall."""
    monkeypatch.setattr(loop_merge_step, "RERUN_HEADS", set())
    now = {"at": datetime.fromisoformat(_EVENTS[0]["occurred_at"])}
    github = fake(now)
    events: list[tuple[str, dict[str, object]]] = []

    def emit(name: str, payload: dict[str, object]) -> None:
        events.append((name, payload))

    sweep = loop_merge_step.loop_red_sweep(lambda: cast("GitHubAdapter", github), emit)

    def clock() -> float:
        return now["at"].timestamp()

    sweep.clock = clock
    while now["at"] < _STALL_AT + timedelta(minutes=2):
        sweep()
        stall_watch.watch_pass([github.snapshot()], "replayed", emit, now["at"])
        now["at"] += timedelta(minutes=2)
    return github, events


def _stalls(events: list[tuple[str, dict[str, object]]]) -> list[tuple[object, object]]:
    return [(p["rule"], p["subject"]) for name, p in events if name == "flow.stalled"]


def test_the_replayed_trace_no_longer_stalls_pr_3952(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC1: the sweep reruns PR #3952 once, notes its failed rerun, and red-not-handed-back never stalls."""
    assert (_STALL["payload"]["rule"], _STALL["payload"]["subject"]) == ("red-not-handed-back", "PR #3952")
    github, events = _replayed(monkeypatch)
    assert len(github.reruns) == 1
    assert WAITING.red_note("3952") == FAILED_AGAIN
    assert red_pr_sweep.handed_back("3952", _HEAD)
    assert _stalls(events) == []


def test_without_the_look_after_the_rerun_the_stall_of_23_57_comes_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The replay can fail: forget the rerun the sweep asked and the recorded stall returns."""

    def stalled_only(self: RedPrSweep, issue: str, pr: str, stalled: frozenset[str]) -> None:
        if pr in stalled:  # the early look of issue #3429, before issue #3975
            self._note(pr, asked=self._ask_rerun(issue, pr), otherwise=FAILED_AGAIN)

    monkeypatch.setattr(RedPrSweep, "_red_again", stalled_only)
    _github, events = _replayed(monkeypatch)
    assert _stalls(events) == [("red-not-handed-back", "PR #3952")]


def test_a_failed_again_note_does_not_cover_a_newer_head() -> None:
    """A new red head has not had its rerun yet, so the note kept for the old head leaves it named."""
    WAITING.note_red("3952", FAILED_AGAIN)
    WAITING.note_red("3952@head", _HEAD)
    assert red_pr_sweep.handed_back("3952", _HEAD)
    assert not red_pr_sweep.handed_back("3952", "a-newer-head")


def test_a_rerun_that_goes_green_is_not_noted_as_failed_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """The second look after the rerun leaves a green PR alone: no failed-again note and no draft."""
    WAITING.note_red("3952", "")
    github, _events = _replayed(monkeypatch, _RerunPassesGitHub)
    assert len(github.reruns) == 1
    assert WAITING.red_note("3952") != FAILED_AGAIN
    assert github.drafted == []
