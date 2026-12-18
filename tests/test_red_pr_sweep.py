"""The loop hands back every red delivery PR, even one it never saw turn red (issue #1493)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.board import BoardIssue
from dev_org.core.ci_handback import CI_EVENT, CiHandback, holding_red_drafts
from dev_org.core.merge import MergePolicy, MergeService, PullRequest
from dev_org.core.ready_on_ci_round import WAITING, WaitingDrafts, with_ready_on_ci
from dev_org.core.red_pr_sweep import (
    HANDED_BACK,
    SWEPT_EVENT,
    WAITING_RERUN,
    RedPrSweep,
    noting,
)
from dev_org.gateway.github_ci_handback import red_prs_on, red_run_source, rerun_on

if TYPE_CHECKING:
    from pathlib import Path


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
