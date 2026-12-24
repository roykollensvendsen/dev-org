"""A red PR handed back with no new commit for two hours is closed and its issue freed (issue #3625)."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from dev_org.core import red_runs
from dev_org.core.board import BoardIssue, wait_reasons
from dev_org.core.ci_handback import FAILED_AGAIN_EVENT
from dev_org.core.ready_on_ci_round import WaitingDrafts
from dev_org.core.red_pr_sweep import RELIEVED_EVENT, RedPrSweep, noting, relief_on
from dev_org.loop_wiring.merge_step import loop_red_sweep

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.gateway.github import GitHubAdapter

HEAD = "c0ffee" * 6
T0 = 1_766_511_600.0  # 23 December, 17.40 UTC, when PR #3390 went back to its engine
FAILURE = "tests/test_rows.py::test_every_row_sits_where_its_rule_puts_it - AssertionError: row 4"


class _GitHub:
    """PR #3390 on issue #3307, red on its head with one failing test."""

    def __init__(self) -> None:
        self.open = {"3390": HEAD}
        self.comments: list[tuple[str, str]] = []
        self.deleted_branches: list[str] = []

    def pr_head(self, *, pr: str) -> dict[str, object]:
        head = self.open.get(pr)
        return {"state": "open" if head else "closed", "head": head or ""}

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        return [{"name": "checks (3.14)", "head_sha": self.open.get(pr), "log": f"x\nFAILED {FAILURE}\n"}]

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        if fields.get("state") == "closed":
            self.open.pop(external_id, None)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


def _replay(tmp_path: Path) -> tuple[_GitHub, RedPrSweep, list[tuple[str, dict[str, object]]], list[float]]:
    """PR #3390 handed back at ``T0``; a sweep whose wall clock the test moves."""
    register = WaitingDrafts(tmp_path / "waiting.json")
    register.hold_for_handback("3307", "3390")
    events: list[tuple[str, dict[str, object]]] = []
    now = [T0]
    emit = noting(lambda kind, payload: events.append((kind, payload)), register, wall=lambda: now[0])
    emit(FAILED_AGAIN_EVENT, {"pr": "3390", "head_sha": HEAD})
    github = _GitHub()
    sweep = RedPrSweep(
        list,
        lambda kind, payload: events.append((kind, payload)),
        register=register,
        relieve=relief_on(lambda: github),
        wall=lambda: now[0],
    )
    return github, sweep, events, now


def _issue(github: _GitHub) -> BoardIssue:
    return BoardIssue(external_id="3307", title="rows", has_open_pr=bool(github.open))


def test_pr_3390_is_closed_after_two_hours_and_3307_is_picked_again(tmp_path: Path) -> None:
    github, sweep, _events, now = _replay(tmp_path)
    now[0] = T0 + 3600
    sweep()
    assert "3390" in github.open
    assert "it already has an open PR" in wait_reasons(_issue(github))
    now[0] = T0 + 7200
    sweep()
    assert "3390" not in github.open
    assert "it already has an open PR" not in wait_reasons(_issue(github))


def test_the_failing_test_and_its_message_go_on_the_issue(tmp_path: Path) -> None:
    github, sweep, _events, now = _replay(tmp_path)
    now[0] = T0 + 7200
    sweep()
    on_issue = [body for number, body in github.comments if number == "3307"]
    assert len(on_issue) == 1
    assert FAILURE in on_issue[0]


def test_the_close_is_recorded_as_relieved_with_the_branch_kept(tmp_path: Path) -> None:
    github, sweep, events, now = _replay(tmp_path)
    now[0] = T0 + 7300
    sweep()
    relieved = [payload for kind, payload in events if kind == RELIEVED_EVENT]
    assert relieved == [
        {
            "rule": "handed-back-no-rework",
            "pr": "3390",
            "issue": "3307",
            "waited_s": 7300,
            "branch_kept": True,
        }
    ]
    assert github.deleted_branches == []
    assert sweep.register.handback_issues() == frozenset()


def test_a_repeated_hand_back_on_the_same_head_keeps_the_first_time(tmp_path: Path) -> None:
    github, sweep, _events, now = _replay(tmp_path)
    now[0] = T0 + 7000
    noting(lambda _k, _p: None, sweep.register, wall=lambda: now[0])(
        FAILED_AGAIN_EVENT, {"pr": "3390", "head_sha": HEAD}
    )
    now[0] = T0 + 7200
    sweep()
    assert "3390" not in github.open


def test_a_new_commit_leaves_the_pr_open(tmp_path: Path) -> None:
    github, sweep, events, now = _replay(tmp_path)
    github.open["3390"] = "f" * 40
    now[0] = T0 + 7200
    sweep()
    sweep()
    assert "3390" in github.open
    assert not [kind for kind, _ in events if kind == RELIEVED_EVENT]


def test_a_failed_close_is_reported_and_tried_again_on_the_next_pass(tmp_path: Path) -> None:
    github, sweep, events, now = _replay(tmp_path)
    working = relief_on(lambda: github)
    calls = []

    def flaky(issue: str, pr: str, head: str, waited_s: float) -> bool:
        calls.append(pr)
        if len(calls) == 1:
            reason = "GitHub answered 502"
            raise RuntimeError(reason)
        return working(issue, pr, head, waited_s)

    sweep.relieve = flaky
    now[0] = T0 + 7200
    sweep()
    assert "3390" in github.open
    assert [payload["pr"] for kind, payload in events if kind == "ci.red_sweep_failed"] == ["3390"]
    sweep()
    assert "3390" not in github.open
    assert [kind for kind, _ in events].count(RELIEVED_EVENT) == 1


def test_the_loops_own_sweep_closes_a_stalled_pr_over_its_board() -> None:
    github = _GitHub()
    sweep = loop_red_sweep(lambda: cast("GitHubAdapter", github), lambda _kind, _payload: None)
    assert sweep.relieve is not None
    assert sweep.relieve("3307", "3390", HEAD, 7200.0)
    assert "3390" not in github.open
    assert [number for number, _ in github.comments] == ["3390", "3307"]


def test_failed_tests_names_each_failure_once() -> None:
    log = f"FAILED {FAILURE}\nnoise\n  FAILED {FAILURE}\nFAILED tests/a.py::b - c"
    assert red_runs.failed_tests(log) == [FAILURE, "tests/a.py::b - c"]
