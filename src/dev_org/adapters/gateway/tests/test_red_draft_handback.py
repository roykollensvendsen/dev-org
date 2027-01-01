"""A draft kept waiting on CI goes back to its engine when CI is red (issue #1485).

On 18 December four kept drafts sat red for up to an hour: the red look
rewrote each body without its closing line, the draft held its issue no
longer, and the red-CI hand-back was never asked about it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github_ci_handback import red_run_source, rerun_on
from dev_org.core.merge.ci.ci_handback import (
    CI_EVENT,
    MAIN_FAILURE_EVENT,
    CiHandback,
    holding_red_drafts,
    review_or_ci,
)
from dev_org.core.merge.drafts import ready_on_ci, ready_on_ci_round
from dev_org.core.merge.gate.review_retry import ReviewRetry
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    import pathlib

_HEAD = "88ccff46409dfb67bef359008b18f15f8bea19ee"
_FAILED = "FAILED tests/test_owners.py::test_repo_name - assert 'dev-org' == 'x'"


class FakeGitHub:
    """One kept draft on PR #1474 for issue #1458, red on its head; reruns count up the attempt."""

    def __init__(self) -> None:
        self.attempt = 1
        self.reruns: list[str] = []
        self.bodies: dict[str, str] = {}

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        return {"checks (3.14, 3)": "failure"} if sha == _HEAD else {}

    def pr_head(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "open", "merged": False, "head": _HEAD}

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        self.bodies[pr] = body

    def list_open_prs(self) -> list[dict[str, object]]:
        return [
            {"number": "1474", "branch": "devorg/1458-each-module-names", "draft": True, "head_sha": _HEAD}
        ]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return []

    def checks_in_progress(self, *, pr: str) -> bool:
        del pr
        return False

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        job = {"name": "checks (3.14, 3)", "run_id": "77", "run_attempt": self.attempt, "head_sha": _HEAD}
        return [job | {"log": f"collected 9 items\n{_FAILED}\n"}]

    def rerun_failed_jobs(self, *, run_id: str) -> None:
        self.reruns.append(run_id)
        self.attempt += 1

    def main_failed_tests(self) -> list[str]:
        return []

    def mark_pr_draft(self, pr: str) -> None: ...

    def add_issue_label(self, external_id: str, label: str) -> None: ...

    def add_issue_comment(self, external_id: str, body: str) -> None: ...


class MainAlsoRed(FakeGitHub):
    """The same red run, while main's latest run failed the very same test."""

    def main_failed_tests(self) -> list[str]:
        return ["tests/test_owners.py::test_repo_name"]


def _red_kept_draft(github: FakeGitHub, tmp_path: pathlib.Path) -> ready_on_ci_round.WaitingDrafts:
    """The round's look at the kept draft, which finds CI red on its head."""
    register = ready_on_ci_round.WaitingDrafts(tmp_path / "waiting-on-ci.json")
    draft = ready_on_ci.WaitingDraft(pr="1474", head=_HEAD, criteria={"1": "t"}, closing_line="Closes #1458")
    register.add(draft)
    outcomes = ready_on_ci_round.look_round(github, lambda *_: None, register)
    assert outcomes == {"1474": ready_on_ci.KEPT_DRAFT}
    assert "Closes #1458" not in github.bodies["1474"]  # the body no longer holds the issue
    return register


def _rounds(
    github: FakeGitHub, register: ready_on_ci_round.WaitingDrafts, rounds: int
) -> list[tuple[str, dict[str, object]]]:
    """Run the loop's sent-back step ``rounds`` times over the board, as the loop wires it."""
    events: list[tuple[str, dict[str, object]]] = []

    def emit(name: str, payload: dict[str, object]) -> None:
        events.append((name, payload))

    red_ci = CiHandback(
        source=red_run_source(lambda: github),
        give_up=lambda _red: None,
        rerun=rerun_on(lambda: github),
        main_failures=github.main_failed_tests,
        emit=emit,
    )
    retry = ReviewRetry(source=review_or_ci(lambda _issue: None, red_ci))
    board = holding_red_drafts(
        lambda: [BoardIssue(external_id="1458", title="owners")], register.handback_issues
    )
    for _ in range(rounds):
        retry.reopen(board(), started=set(), running=(), emit=emit)
    return events


def test_red_kept_draft_is_rerun_once_then_handed_back(tmp_path: pathlib.Path) -> None:
    github = FakeGitHub()
    register = _red_kept_draft(github, tmp_path)

    events = _rounds(github, register, rounds=2)

    assert github.reruns == ["77"]
    handed = [payload for name, payload in events if name == CI_EVENT]
    assert len(handed) == 1
    assert handed[0]["external_id"] == "1458"
    assert handed[0]["pr"] == "1474"


def test_red_kept_draft_is_forgotten_by_the_next_attempt(tmp_path: pathlib.Path) -> None:
    register = _red_kept_draft(FakeGitHub(), tmp_path)
    assert register.handback_issues() == {"1458"}

    register.release_handback("1474")

    assert register.handback_issues() == frozenset()


def test_red_kept_draft_failing_only_mains_tests_is_not_handed_back(tmp_path: pathlib.Path) -> None:
    github = MainAlsoRed()
    register = _red_kept_draft(github, tmp_path)

    events = _rounds(github, register, rounds=3)

    names = [name for name, _ in events]
    assert CI_EVENT not in names
    assert MAIN_FAILURE_EVENT in names
    assert github.reruns == []
