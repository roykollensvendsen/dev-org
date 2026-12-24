"""A PR red only from a test it never touched is rerun, kept open, and the test reported (issue #3829)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.ready_on_ci_round import WaitingDrafts
from dev_org.core.red_pr_sweep import SWEPT_EVENT, RedPrSweep
from dev_org.core.unrelated_red import (
    UNRELATED_RERUN_EVENT,
    UNSTABLE_FILED_EVENT,
    RedFailures,
    UnrelatedReds,
    unrelated_tests,
)
from dev_org.loop_wiring.unrelated_red import failures_from

if TYPE_CHECKING:
    from pathlib import Path

RACE = "tests/test_refill_sources.py::test_no_agents_module_holds_the_hotspot_cleanups"
RACE_TEXT = "from dev_org.core import refill_hotspots\nfrom dev_org.agents.refill import sources\n"
#: What PR #3771 (issue #3748) changed: none of it is the racing test or what it imports.
PR_3771_FILES = ("src/dev_org/core/backlog_groom.py", "tests/test_backlog_groom.py")
RUN = "https://github.com/roykollensvendsen/dev-org/actions/runs/777"


def _failures(*, attempt: int, changed: tuple[str, ...] = PR_3771_FILES) -> RedFailures:
    return RedFailures(
        tests=(RACE,),
        changed=changed,
        texts={"tests/test_refill_sources.py": RACE_TEXT},
        link=f"{RUN}/attempts/{attempt}",
        rerun=attempt > 1,
    )


class _Replay:
    """PR #3771's runs, one per look, with every rerun, issue and event the sweep made."""

    def __init__(self, runs: list[RedFailures]) -> None:
        self.runs = runs
        self.reruns: list[tuple[str, str]] = []
        self.filed: list[tuple[str, str]] = []
        self.events: list[tuple[str, dict[str, object]]] = []
        self.drafted: list[str] = []

    def failures(self, _pr: str) -> RedFailures:
        return self.runs[0]

    def file(self, title: str, body: str) -> str:
        self.filed.append((title, body))
        return "3900"

    def sweep(self, register: WaitingDrafts) -> RedPrSweep:
        unrelated = UnrelatedReds(
            failures=self.failures,
            rerun=lambda issue, pr: self.reruns.append((issue, pr)),
            file=self.file,
            emit=lambda event, payload: self.events.append((event, payload)),
        )
        return RedPrSweep(
            lambda: [("3748", "3771")],
            lambda event, payload: self.events.append((event, payload)),
            register=register,
            every_s=0.0,
            clock=lambda: 10_000.0,
            draft=self.drafted.append,
            limit_s=0.0,
            unrelated=unrelated,
        )

    def look(self, sweep: RedPrSweep) -> list[tuple[str, str]]:
        held = sweep()
        self.runs = self.runs[1:] or self.runs
        return held


def test_a_failure_only_in_an_untouched_test_is_unrelated() -> None:
    assert unrelated_tests(_failures(attempt=1)) == (RACE,)
    assert unrelated_tests(_failures(attempt=1, changed=("tests/test_refill_sources.py",))) == ()
    assert unrelated_tests(_failures(attempt=1, changed=("src/dev_org/core/refill_hotspots.py",))) == ()
    assert unrelated_tests(_failures(attempt=1, changed=("src/dev_org/agents/refill/sources.py",))) == ()
    assert unrelated_tests(_failures(attempt=1, changed=("uv.lock",))) == ()


def test_a_lint_failure_naming_no_test_is_never_unrelated() -> None:
    jobs: list[dict[str, object]] = [
        {"run_id": "777", "run_attempt": 1, "log": f"FAILED {RACE} - AssertionError"},
        {"run_id": "777", "run_attempt": 1, "log": "ruff: E501 line too long"},
    ]
    found = failures_from("roykollensvendsen/dev-org", jobs, list(PR_3771_FILES))
    assert found is not None
    assert found.unnamed
    assert unrelated_tests(found) == ()


def test_an_unrelated_red_pr_is_rerun_once_and_left_open(tmp_path: Path) -> None:
    replay = _Replay([_failures(attempt=1)])
    held = replay.look(replay.sweep(WaitingDrafts(tmp_path / "w.json")))
    assert held == []
    assert replay.reruns == [("3748", "3771")]
    assert replay.drafted == []
    assert SWEPT_EVENT not in [event for event, _ in replay.events]
    assert UNRELATED_RERUN_EVENT in [event for event, _ in replay.events]


def test_a_red_pr_failing_its_own_test_is_held_as_before(tmp_path: Path) -> None:
    replay = _Replay([_failures(attempt=1, changed=("tests/test_refill_sources.py",))])
    held = replay.look(replay.sweep(WaitingDrafts(tmp_path / "w.json")))
    assert held == [("3748", "3771")]
    assert replay.reruns == []


def test_pr_3771_replayed_is_kept_open_rerun_once_and_its_test_filed_once(tmp_path: Path) -> None:
    replay = _Replay([_failures(attempt=1), _failures(attempt=2), _failures(attempt=2)])
    register = WaitingDrafts(tmp_path / "w.json")
    sweep = replay.sweep(register)
    held = [pair for _ in range(3) for pair in replay.look(sweep)]
    assert held == []
    assert replay.drafted == []
    assert replay.reruns == [("3748", "3771")]
    assert len(replay.filed) == 1
    title, body = replay.filed[0]
    assert RACE in title
    assert f"{RUN}/attempts/1" in body
    assert f"{RUN}/attempts/2" in body
    filed = [payload for event, payload in replay.events if event == UNSTABLE_FILED_EVENT]
    assert filed == [
        {"pr": "3771", "test": RACE, "issue": "3900", "runs": [f"{RUN}/attempts/1", f"{RUN}/attempts/2"]}
    ]
