"""A draft whose checks failed stays open, and the retry continues it (issue #942).

On 15 December most unfinished drafts were sound code that hit one fault, and
the retry started again from main. These tests run two attempts with a
stand-in engine and a failing local check, and show the second attempt
starting from the first attempt's last commit on the same pull request.
"""

from __future__ import annotations

import pathlib
import subprocess
from typing import Any, cast

from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.model.board.board_holds import issues_held_by_open_prs


def _git(where: pathlib.Path, *args: str) -> str:
    """Run git in a folder and return stdout; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def _repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """A working copy with one commit on main and a bare origin."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", "test@dev-org.local")
    _git(work, "config", "user.name", "dev-org test")
    (work / "docs").mkdir()
    (work / "docs" / "README.md").write_text("Docs root.\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "init")
    _git(work, "remote", "add", "origin", str(origin))
    _git(work, "push", "-u", "origin", "main")
    return work


class _Gateway:
    """A gateway double: one PR per branch, a release that is recorded."""

    def __init__(self) -> None:
        """Start with no PRs and no releases."""
        self.prs: dict[str, str] = {}
        self.released: list[str] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue's fields."""
        return {"external_id": external_id, "title": "Improve the docs", "body": "Improve the docs."}

    def open_pr(self, *, branch: str, **fields: object) -> str:
        """Open one PR per branch; a second call returns the same PR."""
        del fields
        return self.prs.setdefault(branch, f"PR-{len(self.prs) + 1}")

    def find_pr(self, *, branch: str) -> str | None:
        """The open PR on a branch, or None."""
        return self.prs.get(branch)

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Record a release; this test expects none."""
        del branch, head_sha, issue
        self.released.append(pr)
        return f"partial/{pr}"


class _StepEngine:
    """A stand-in engine that records where it started and adds one commit."""

    def __init__(self) -> None:
        """Start with no recorded attempts."""
        self.started_at: list[str] = []

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Note the head it starts from, then commit the next step."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        self.started_at.append(_git(where, "rev-parse", "HEAD").strip())
        step = len(self.started_at)
        (where / "docs" / f"step-{step}.md").write_text(f"Step {step}.\n")
        _git(where, "add", ".")
        _git(where, "commit", "-m", f"docs: Add step {step} of the docs")
        return _git(where, "rev-parse", "HEAD").strip()


def test_a_second_attempt_starts_from_the_first_attempts_last_commit(tmp_path: pathlib.Path) -> None:
    """AC1 and AC2: the failed draft stays open and the retry continues it, not main."""
    work = _repo(tmp_path)
    gateway = _Gateway()
    engine = _StepEngine()
    events: list[dict[str, object]] = []

    def runner() -> DeliveryRunner:
        return DeliveryRunner(
            workspace=work,
            gateway=cast("Any", gateway),
            engine=cast("Any", engine),
            engine_budget_s=60,
            verify_commands=("false",),
            worktrees_root=tmp_path / "trees",
            event_sink=events.append,
        )

    first = runner().deliver(external_id="GH-942")
    assert first["draft"] is True
    assert first["outcome"] == "failed"
    assert gateway.released == []  # the draft stays open
    kinds = [e["event_type"] for e in events]
    assert "delivery.draft_kept_for_retry" in kinds
    assert "delivery.continued" not in kinds
    first_head = str(first["verified_head"])

    # The local branch and its tree are gone; only origin and the open PR remain.
    branch = str(first["branch"])
    _git(work, "worktree", "remove", "--force", str(tmp_path / "trees" / branch))
    _git(work, "branch", "-D", branch)

    # The first delivery may take more than one engine turn within its budget,
    # so the second delivery's first turn is found by count, not by position.
    turns_before = len(engine.started_at)
    second = runner().deliver(external_id="GH-942")
    main_head = _git(work, "rev-parse", "origin/main").strip()
    assert engine.started_at[turns_before] == first_head
    assert engine.started_at[turns_before] != main_head
    assert second["pr"] == first["pr"]  # the same pull request
    assert second["branch"] == branch
    continued = [e for e in events if e["event_type"] == "delivery.continued"]
    assert len(continued) == 1
    payload = continued[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["pr"] == first["pr"]


def test_a_failed_draft_does_not_hold_its_own_issue_on_the_board() -> None:
    """AC1: the loop picks the issue again while its failed draft stays open."""
    prs = [
        {
            "number": 1,
            "headRefName": "devorg/942-a",
            "body": "",
            "isDraft": True,
            "labels": [{"name": "partial"}],
        },
        {
            "number": 2,
            "headRefName": "devorg/943-b",
            "body": "",
            "isDraft": True,
            "labels": [{"name": "partial"}, {"name": "needs:split"}],
        },
        {"number": 3, "headRefName": "devorg/944-c", "body": "", "isDraft": False, "labels": []},
    ]

    held = issues_held_by_open_prs(prs, branch_issue=lambda name: name.removeprefix("devorg/").split("-")[0])

    assert held == frozenset({"943", "944"})


def test_a_continued_draft_is_brought_up_to_date_with_main(tmp_path: pathlib.Path) -> None:
    """AC1: when main moved, the retry starts from the draft's work rebased onto main."""
    work = _repo(tmp_path)
    gateway = _Gateway()
    engine = _StepEngine()

    def runner() -> DeliveryRunner:
        return DeliveryRunner(
            workspace=work,
            gateway=cast("Any", gateway),
            engine=cast("Any", engine),
            engine_budget_s=60,
            verify_commands=("false",),
            worktrees_root=tmp_path / "trees",
        )

    first = runner().deliver(external_id="GH-942")
    assert first["draft"] is True

    # Someone else lands a change on main while the draft waits.
    other = tmp_path / "other"
    _git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), str(other))
    _git(other, "config", "user.email", "test@dev-org.local")
    _git(other, "config", "user.name", "dev-org test")
    (other / "NEWS.md").write_text("News on main.\n")
    _git(other, "add", ".")
    _git(other, "commit", "-m", "docs: Add news")
    _git(other, "push", "-q", "origin", "main")

    # The first delivery may take more than one engine turn within its budget,
    # so the second delivery's first turn is found by count, not by position.
    turns_before = len(engine.started_at)
    second = runner().deliver(external_id="GH-942")
    start = engine.started_at[turns_before]
    tree = tmp_path / "trees" / str(first["branch"])
    main_head = _git(work, "rev-parse", "origin/main").strip()
    _git(tree, "merge-base", "--is-ancestor", main_head, start)
    files = _git(tree, "ls-tree", "-r", "--name-only", start)
    assert "docs/step-1.md" in files  # the first attempt's work is kept
    assert "NEWS.md" in files  # and main's new change is in
    assert second["pr"] == first["pr"]
