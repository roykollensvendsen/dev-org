"""A kept draft closes after three failures in a row (issue #945).

A failed draft stays open for the retry (issue #942), but it must still end.
These tests run attempts with a stand-in engine and a failing local check and
show each ending: the third failure in a row closes the draft under a tag and
marks the issue ``needs:split``; a branch that no longer applies to main closes
the draft and the attempt opens a new pull request from main. A fault shared
with other deliveries does not count toward the three.
"""

from __future__ import annotations

import pathlib
import subprocess
from typing import Any, cast

from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.merge.drafts import draft_end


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
    """A gateway double: one open PR per branch, releases and issue labels recorded."""

    def __init__(self) -> None:
        """Start with no PRs, no releases and no labels."""
        self.prs: dict[str, str] = {}
        self.opened = 0
        self.released: list[str] = []
        self.issue_labels: list[tuple[str, str]] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue's fields."""
        return {"external_id": external_id, "title": "Improve the docs", "body": "Improve the docs."}

    def open_pr(self, *, branch: str, **fields: object) -> str:
        """Open a PR on a branch, or return the one already open there."""
        del fields
        if branch not in self.prs:
            self.opened += 1
            self.prs[branch] = f"PR-{self.opened}"
        return self.prs[branch]

    def find_pr(self, *, branch: str) -> str | None:
        """The open PR on a branch, or None."""
        return self.prs.get(branch)

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Close the PR and record the release under a partial tag."""
        del head_sha
        self.released.append(pr)
        self.prs.pop(branch, None)
        return f"partial/{issue}/{pr}"

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Record a label put on the issue."""
        self.issue_labels.append((external_id, label))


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


def _runner(
    tmp_path: pathlib.Path, work: pathlib.Path, gateway: _Gateway, engine: _StepEngine
) -> DeliveryRunner:
    """A runner whose local check always fails, so every attempt ends failed."""
    return DeliveryRunner(
        workspace=work,
        gateway=cast("Any", gateway),
        engine=cast("Any", engine),
        engine_budget_s=60,
        verify_commands=("false",),
        worktrees_root=tmp_path / "trees",
    )


def test_the_third_failure_in_a_row_closes_the_draft_and_asks_for_a_split(tmp_path: pathlib.Path) -> None:
    """AC1: two failures keep the draft; the third closes it with a tag and marks needs:split."""
    work = _repo(tmp_path)
    gateway = _Gateway()
    engine = _StepEngine()

    first = _runner(tmp_path, work, gateway, engine).deliver(external_id="GH-945")
    second = _runner(tmp_path, work, gateway, engine).deliver(external_id="GH-945")
    assert first["outcome"] == second["outcome"] == "failed"
    assert second["pr"] == first["pr"]
    assert gateway.released == []
    assert gateway.issue_labels == []

    _runner(tmp_path, work, gateway, engine).deliver(external_id="GH-945")

    assert gateway.released == [first["pr"]]
    assert gateway.issue_labels == [("GH-945", "needs:split")]
    assert draft_end.read_streak(lambda *a: _git(work, *a), str(first["branch"])) == 0


def test_a_shared_fault_does_not_count_toward_the_three(tmp_path: pathlib.Path) -> None:
    """AC2: failed, failed, shared fault leaves the draft open; the next failure is the third."""
    work = _repo(tmp_path)
    gateway = _Gateway()
    engine = _StepEngine()

    _runner(tmp_path, work, gateway, engine).deliver(external_id="GH-945")
    second = _runner(tmp_path, work, gateway, engine).deliver(external_id="GH-945")
    branch = str(second["branch"])

    def git(*args: str) -> str:
        return _git(work, *args)

    streak = draft_end.read_streak(git, branch)
    assert streak == 2
    # A refusal before the engine started never reaches the draft or its streak.
    assert draft_end.next_streak(streak, draft_end.SHARED_FAULT) == 2
    assert draft_end.read_streak(git, branch) == 2
    assert gateway.released == []

    _runner(tmp_path, work, gateway, engine).deliver(external_id="GH-945")
    assert gateway.released == [second["pr"]]


def test_the_streak_counts_failures_only() -> None:
    """AC2: a failure adds one, a shared fault keeps the count, any other ending starts again."""
    assert draft_end.next_streak(0, "failed") == 1
    assert draft_end.next_streak(2, "failed") == 3
    assert draft_end.next_streak(2, "fault") == 2
    assert draft_end.next_streak(2, "complete") == 0
    assert draft_end.next_streak(2, "partial") == 0


def test_a_branch_that_no_longer_applies_closes_the_draft_and_starts_a_new_pr(tmp_path: pathlib.Path) -> None:
    """AC1: the kept draft is closed with a tag and the issue starts from main in a new PR."""
    work = _repo(tmp_path)
    gateway = _Gateway()
    engine = _StepEngine()
    events: list[dict[str, object]] = []

    first = DeliveryRunner(
        workspace=work,
        gateway=cast("Any", gateway),
        engine=cast("Any", engine),
        engine_budget_s=60,
        verify_commands=("false",),
        worktrees_root=tmp_path / "trees",
    ).deliver(external_id="GH-945")
    assert first["draft"] is True
    assert gateway.released == []

    # Main lands a different version of the same file, so the draft's branch no longer applies.
    other = tmp_path / "other"
    _git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), str(other))
    _git(other, "config", "user.email", "test@dev-org.local")
    _git(other, "config", "user.name", "dev-org test")
    (other / "docs" / "step-1.md").write_text("Main's own step.\n")
    _git(other, "add", ".")
    _git(other, "commit", "-m", "docs: Add main's own step")
    _git(other, "push", "-q", "origin", "main")
    main_head = _git(other, "rev-parse", "HEAD").strip()
    # The first delivery may take more than one engine turn within its budget,
    # so the second delivery's first turn is found by count, not by position.
    turns_before = len(engine.started_at)

    second = DeliveryRunner(
        workspace=work,
        gateway=cast("Any", gateway),
        engine=cast("Any", engine),
        engine_budget_s=60,
        verify_commands=("false",),
        worktrees_root=tmp_path / "trees",
        event_sink=events.append,
    ).deliver(external_id="GH-945")

    assert gateway.released == [first["pr"]]
    assert engine.started_at[turns_before] == main_head
    assert second["pr"] != first["pr"]
    closed = [e for e in events if e["event_type"] == "delivery.draft_closed"]
    assert len(closed) == 1
    payload = closed[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["reason"] == "branch_did_not_apply"
    assert str(payload["tag"]).startswith("partial/")
    assert "delivery.continued" not in [e["event_type"] for e in events]
    assert gateway.issue_labels == []
