"""A stall opened for a red ready pull request makes the red sweep look at once (issue #2645)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast

from dev_org.core.merge.ci import red_pr_sweep
from dev_org.core.merge.ci.red_pr_sweep import EVERY_S, SWEPT_EVENT, RedPrSweep
from dev_org.core.merge.drafts.ready_on_ci_round import WaitingDrafts
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.service.loop.loop_wiring import merge_step as loop_merge_step

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from dev_org.adapters.gateway.github import GitHubAdapter

_RED = ("1458", "1474")


class _Rig:
    """A sweep on a fake clock, whose red pull requests and open stalls the test sets."""

    def __init__(self, tmp_path: Path) -> None:
        self.now = 0.0
        self.reads = 0
        self.red: list[tuple[str, str]] = []
        self.stalls: list[dict[str, object]] = []
        self.events: list[str] = []
        self.register = WaitingDrafts(tmp_path / "waiting.json")
        self.sweep = RedPrSweep(
            self._source,
            lambda name, _: self.events.append(name),
            self.register,
            clock=lambda: self.now,
            stalls=lambda: self.stalls,
        )

    def _source(self) -> list[tuple[str, str]]:
        self.reads += 1
        return self.red

    def call_after_a_minute(self) -> list[tuple[str, str]]:
        self.now += 60.0
        return self.sweep()


def _stall(rule: str, pr: str = "1474") -> dict[str, object]:
    return {"rule": rule, "subject": f"PR #{pr}", "age_minutes": 30}


def test_an_opened_red_stall_is_swept_on_the_next_call(tmp_path: Path) -> None:
    """AC1: inside the hour, the call after the stall opens holds the pull request."""
    rig = _Rig(tmp_path)
    assert rig.sweep() == []
    rig.red = [_RED]
    assert rig.call_after_a_minute() == []  # no stall yet, so the hour still holds

    rig.stalls = [_stall(stall_watch.RED_READY_PR)]
    assert rig.call_after_a_minute() == [_RED]

    assert rig.now < EVERY_S
    assert rig.register.handback_issues() == frozenset({"1458"})
    assert rig.events == [SWEPT_EVENT]


def test_one_open_stall_causes_one_early_look(tmp_path: Path) -> None:
    """AC2: five calls with the same open stall read the source once more, not five times."""
    rig = _Rig(tmp_path)
    rig.sweep()
    rig.stalls = [_stall(stall_watch.RED_READY_PR)]
    for _ in range(5):
        rig.call_after_a_minute()
    assert rig.reads == 2


def test_a_second_or_reopened_stall_gets_its_own_look(tmp_path: Path) -> None:
    rig = _Rig(tmp_path)
    rig.sweep()
    first, second = _stall(stall_watch.RED_READY_PR), _stall(stall_watch.RED_READY_PR, "1476")
    for rig.stalls in ([first], [first, second], [second], [first, second]):
        rig.call_after_a_minute()
    assert rig.reads == 4  # the start, each stall opening, and the first one opening again


def test_a_stall_of_another_rule_causes_no_early_look(tmp_path: Path) -> None:
    rig = _Rig(tmp_path)
    rig.sweep()
    rig.stalls = [_stall(stall_watch.GREEN_NOT_ARMED)]
    rig.call_after_a_minute()
    assert rig.reads == 1


def test_the_work_loops_sweep_reads_the_stall_watch(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC3: the sweep the work command builds looks early once the real stall watch opens a stall."""
    red: list[tuple[str, str]] = []
    monkeypatch.setattr(loop_merge_step, "red_prs_on", lambda _gateway: lambda: list(red))
    monkeypatch.setattr(loop_merge_step, "red_partials_released_on", lambda _gateway, _running: list)
    monkeypatch.setattr(loop_merge_step, "red_from_main_on", lambda _gateway: lambda _issue, _pr: False)
    monkeypatch.setattr(loop_merge_step, "first_rerun_on", lambda _gateway, _emit: lambda _issue: False)
    monkeypatch.setattr(loop_merge_step, "red_without_engine_on", lambda _gateway: list)
    monkeypatch.setattr(loop_merge_step, "red_diagnosis_to_delivery_on", lambda _gateway: list)
    events: list[str] = []
    sweep = loop_merge_step.loop_red_sweep(
        lambda: cast("GitHubAdapter", None), lambda name, _: events.append(name)
    )
    assert sweep() == []
    red.append(_RED)
    assert sweep() == []

    broken = [stall_watch.Broken(stall_watch.RED_READY_PR, "PR #1474")]
    opened = datetime.now(UTC)
    for now in (opened - stall_watch.RED_READY_PR_LIMIT, opened):
        stall_watch.tend(broken, now, "test", lambda *_: None)

    assert sweep() == [_RED]
    assert sweep() == []
    assert events == [SWEPT_EVENT]


def test_the_sweep_and_the_stall_watch_name_the_same_rules() -> None:
    assert {stall_watch.RED_READY_PR, stall_watch.RED_NOT_HANDED_BACK} == red_pr_sweep.STALL_RULES
