"""Lanes keep working and pull requests wait while main is red (issue #3361)."""

from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
from typing import TYPE_CHECKING, cast

import pytest

from dev_org.commands import merge_step_wiring
from dev_org.core import main_wait, ready_on_ci_round
from dev_org.core.board import BoardIssue
from dev_org.core.main_runs import MainRun, Merge
from dev_org.core.main_wait import KeepWorking, MainWait, RedPr
from dev_org.core.main_watch_step import MainWatchStep
from dev_org.core.merge import MergeService, MergeState

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from dev_org.core.merge import MergeGateway
    from dev_org.gateway.github import GitHubAdapter

T0 = dt.datetime(2026, 12, 23, 9, 56, tzinfo=dt.UTC)
MAINS = "tests/test_durations.py::test_most_files_have_a_time"
OWN = "tests/test_mine.py::test_new"


class GitHub:
    """Main's runs, and the open delivery pull requests with the tests each fails."""

    def __init__(self, failing: dict[str, list[str]]) -> None:
        self.failing = failing
        self.main_green = False
        self.running: set[str] = set()
        self.updated: list[str] = []
        self.refuses: set[str] = set()

    def main_runs(self) -> list[MainRun]:
        red = MainRun("r" * 40, T0, green=False, failing_tests=("checks",), run_id="7")
        green = MainRun("g" * 40, T0 + dt.timedelta(minutes=70), green=True, run_id="8")
        return [red, green] if self.main_green else [red]

    def main_run_logs(self, run_id: str) -> list[str]:
        return [f"FAILED {MAINS} - boom"] if run_id == "7" else []

    def main_merges(self) -> list[Merge]:
        return []

    def open_issue_titled(self, mark: str) -> str | None:
        del mark
        return None if self.main_green else "900"

    def revert_pr_open(self) -> bool:
        return False

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        raise NotImplementedError(title, body, labels)

    def open_revert_pr(self, *, merge: Merge, reason: str) -> str:
        raise NotImplementedError(merge, reason)

    def close_main_issue(self, number: str, *, comment: str) -> None:
        raise NotImplementedError(number, comment)

    def list_open_prs(self) -> list[dict[str, object]]:
        newest_first = sorted(self.failing, key=int, reverse=True)
        return [
            {"number": pr, "branch": f"devorg/{int(pr) - 1000}-x", "head_sha": f"h{pr}"}
            for pr in newest_first
        ]

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        log = "\n".join(f"FAILED {test} - boom" for test in self.failing[pr])
        return [{"name": "checks", "run_id": pr, "head_sha": f"h{pr}", "log": log}] if log else []

    def checks_in_progress(self, *, pr: str) -> bool:
        return pr in self.running

    def rebase_pr(self, *, pr: str) -> bool:
        if pr in self.refuses:
            return False
        self.updated.append(pr)
        self.running.add(pr)
        return True


class Rig:
    """The loop's own watch and merge-step round over one stand-in GitHub, with a clock."""

    def __init__(self, github: GitHub, wait: MainWait, lanes: int) -> None:
        self.github = github
        self.wait = wait
        self.events: list[tuple[str, dict[str, object]]] = []
        self.at = T0 + dt.timedelta(minutes=5)
        wait.now = lambda: self.at
        keep = KeepWorking(lanes, lambda run_id: [MAINS] if run_id == "7" else [], wait)
        watch = MainWatchStep(github, self._emit, lambda: self.at, keep=keep)
        self.fetch = watch.guard(self._board)
        self.round = merge_step_wiring.main_round_on(lambda: cast("GitHubAdapter", github), self._emit)

    def _emit(self, name: str, payload: dict[str, object]) -> None:
        self.events.append((name, payload))

    def _board(self) -> list[BoardIssue]:
        ready = frozenset({"ready", "prio:1", "type:delivery"})
        return [BoardIssue("5", "other work", labels=ready), BoardIssue("900", "Main is red", labels=ready)]

    def offered(self) -> list[str]:
        return [issue.external_id for issue in self.fetch()]

    def last_red(self) -> dict[str, object]:
        return [payload for name, payload in self.events if name == "main.red"][-1]

    def later(self, minutes: int) -> None:
        self.at += dt.timedelta(minutes=minutes)


@pytest.fixture
def wait(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MainWait:
    """The process's one red main, kept in a file of this test's own."""
    monkeypatch.setattr(main_wait.MAIN, "_path", tmp_path / "main-wait.json")
    monkeypatch.setattr(main_wait.MAIN, "now", lambda: T0)
    monkeypatch.setattr(ready_on_ci_round.WAITING, "_path", tmp_path / "waiting.json")
    return main_wait.MAIN


def test_lanes_go_on_until_too_many_wait_or_two_hours_pass(wait: MainWait) -> None:
    """AC1: the lanes keep taking issues, stop at as many waiting PRs as lanes, and stop after two hours."""
    github = GitHub({"3308": [MAINS]})
    rig = Rig(github, wait, lanes=2)
    assert rig.offered() == ["900", "5"]
    rig.round()
    assert rig.offered() == ["900", "5"]
    assert rig.last_red()["held"] is False
    github.failing["3311"] = [MAINS]
    rig.round()
    assert rig.offered() == ["900"]
    assert "2 pull requests already wait for main" in str(rig.last_red()["idle"])
    del github.failing["3311"]
    rig.round()
    assert rig.offered() == ["900", "5"]
    rig.later(120)
    assert rig.offered() == ["900"]
    assert "over two hours" in str(rig.last_red()["idle"])


def test_an_unknown_failing_test_holds_the_lanes(wait: MainWait) -> None:
    """Without a named test nothing tells main's failure from a delivery's own."""
    wait.note_red(since=T0, issue="900", tests=[])
    assert wait.hold_reason(4) == "the test that fails on main is not known"


def test_only_mains_test_makes_a_pr_wait() -> None:
    """AC1: a failure of its own, or a job that names no test, is never main's."""
    assert main_wait.only_from([MAINS], [f"FAILED {MAINS} - x"])
    assert not main_wait.only_from([MAINS], [f"FAILED {MAINS} - x\nFAILED {OWN} - y"])
    assert not main_wait.only_from([MAINS], [f"FAILED {MAINS} - x", "ruff: 3 errors"])
    assert not main_wait.only_from([MAINS], [])


def test_waiting_prs_are_brought_up_two_at_a_time_oldest_first(wait: MainWait) -> None:
    """AC2: main turns green, and the queue moves by itself, never more than two being checked."""
    github = GitHub({pr: [MAINS] for pr in ("3341", "3308", "3332", "3311")})
    rig = Rig(github, wait, lanes=9)
    rig.offered()
    rig.round()
    assert wait.waiting() == ["3308", "3311", "3332", "3341"]
    assert github.updated == []
    github.main_green = True
    rig.offered()
    rig.round()
    rig.later(10)
    rig.round()
    assert github.updated == ["3308", "3311"]
    github.running.discard("3308")
    github.failing["3308"] = []
    rig.round()
    assert github.updated == ["3308", "3311", "3332"]
    assert wait.reason("3341") == "waits its turn to be brought up to date with the mended main"


def test_a_pr_github_will_not_update_goes_back_to_its_engine(wait: MainWait) -> None:
    """A refused update neither holds the queue nor is asked for again and again."""
    github = GitHub({"3308": [MAINS], "3311": [MAINS]})
    github.refuses.add("3308")
    rig = Rig(github, wait, lanes=9)
    rig.offered()
    rig.round()
    github.main_green = True
    rig.offered()
    rig.round()
    rig.round()
    assert github.updated == ["3311"]
    assert ready_on_ci_round.WAITING.handback_held() == {"2308": "3308"}
    assert [name for name, _ in rig.events].count(main_wait.REFUSED_EVENT) == 1


def _merge_reason(wait: MainWait, pr: str, *, partial: bool) -> str:
    """What the merge pass says about one pull request, a stale partial draft or a ready one."""
    service = MergeService(gateway=cast("MergeGateway", object()), state=MergeState())
    service.waits_for_main = wait.reason
    snapshot = {"number": pr, "branch": "devorg/2308-x", "draft": partial, "labels": ["partial"] * partial}
    decision = service.evaluate(snapshot)
    assert decision.action == "skip"
    return decision.reason


def test_a_pr_red_only_from_main_is_kept_updated_and_checked_again(wait: MainWait) -> None:
    """AC3: red main, a PR failing only main's test, then a green main: kept, updated, re-checked."""
    github = GitHub({"3308": [MAINS], "3350": [MAINS, OWN]})
    rig = Rig(github, wait, lanes=4)
    source = merge_step_wiring.red_runs_not_mains(lambda: cast("GitHubAdapter", github))
    waits, own = (BoardIssue(f"GH-{n}", "x", has_open_pr=True) for n in ("2308", "2350"))
    rig.offered()
    rig.round()

    # Kept: never handed back, never closed, and the merge pass says why.
    assert source(waits) is None
    red = source(own)
    assert red is not None
    assert red.pr == "3350"
    assert wait.holding(lambda _issue: False)("2308")
    assert not wait.holding(lambda _issue: False)("2350")
    for partial in (True, False):
        assert _merge_reason(wait, "3308", partial=partial).startswith("waits for main")

    # Updated, and checked again, once main is green.
    github.main_green = True
    rig.offered()
    rig.round()
    assert github.updated == ["3308"]
    assert github.running == {"3308"}
    assert (main_wait.UPDATED_EVENT, "3308") in [(name, data.get("pr")) for name, data in rig.events]

    # A failure on the mended main is its own, and goes back to the engine.
    github.running.clear()
    rig.later(10)
    rig.round()
    assert source(waits) is not None


def test_a_draft_waiting_on_ci_is_updated_in_its_turn(wait: MainWait) -> None:
    """While main is red a branch update is queued; it runs at once when main is green and there is room."""
    updated: list[str] = []
    update = merge_step_wiring.in_turn(lambda _issue, pr: updated.append(pr))
    wait.note_red(since=T0, issue=None, tests=[MAINS])
    update("5", "3308")
    assert (updated, wait.waiting(), wait.spared("3308")) == ([], ["3308"], True)
    wait.note_green()
    update("6", "3311")
    assert updated == ["3311"]


def test_the_local_checks_leave_out_only_mains_failing_test(wait: MainWait, tmp_path: Path) -> None:
    """AC1: a delivery's own checks skip main's test, and still fail on any other."""
    wait.note_red(since=T0, issue="900", tests=[MAINS])
    assert wait.excused("GH-5", ["src/dev_org/core/other.py"]) == (MAINS,)
    assert wait.excused("900", []) == ()  # the issue that mends main is judged by it
    assert wait.excused("5", ["tests/test_durations.py"]) == ()

    folder = tmp_path / "project"
    (folder / "tests").mkdir(parents=True)
    (folder / "tests/test_durations.py").write_text(
        "def test_most_files_have_a_time():\n    assert False\n\ndef test_other():\n    assert False\n"
    )
    env: dict[str, str] = {}
    main_wait.leave_out(env, wait.excused("5", []))
    ran = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:randomly", "-p", "no:cacheprovider", "tests"],
        cwd=folder,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert "1 failed, 1 deselected" in ran.stdout
    assert "test_other" in ran.stdout
    assert MAINS in main_wait.known_red_lines({main_wait.KNOWN_RED: [MAINS]})[0]


def test_a_restarted_loop_still_knows_who_waits_and_a_damaged_file_starts_empty(tmp_path: Path) -> None:
    path = tmp_path / "main-wait.json"
    first = MainWait(path, lambda: T0)
    first.note_red(since=T0, issue="900", tests=[MAINS])
    assert first.claims(RedPr("GH-5", "3308", (f"FAILED {MAINS} - x",)))
    assert MainWait(path, lambda: T0).waiting() == ["3308"]
    path.write_text(json.dumps({"queue": [], "tests": "x"}))
    assert MainWait(path, lambda: T0).waiting() == []
