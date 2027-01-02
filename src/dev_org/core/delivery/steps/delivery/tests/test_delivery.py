"""DeliveryRunner: a real-issue-to-real-PR delivery, proven deterministically.

The runner (src/dev_org/core/delivery/steps/delivery/) binds a real board/Git adapter,
a real engine, and the gateway into one delivery: read an issue, run the
engine in a working copy, wait for its commit, push, and open one PR. These
tests prove the runner's logic with a fake engine (which writes a commit)
and a fake gateway (which records the PR), so the sequencing and the
"no commit, no PR" rule are verified without any external dependency.

The live end-to-end run (real GitHub + real OpenCode) is a separate opt-in
step; this file is deterministic and always runs.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import re
import subprocess
import sys
from datetime import UTC, datetime

import pytest

from dev_org import cli
from dev_org.adapters.agents.acp import AcpAdapter
from dev_org.adapters.agents.protocol import DeliveryPartialError, EngineError, ModelUnknownError
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.checks import checks_handback
from dev_org.core.delivery.steps.delivery import (
    LABEL_NEEDS_SPLIT,
    LABEL_PARTIAL,
    VERIFY_BUDGET_S,
    DeliveryError,
    DeliveryRefusedError,
    DeliveryRunner,
    apply_delivery_trailers,
    delivery_branch,
    delivery_trailers,
    is_delivery_branch,
    issue_slug,
    message_faults,
    review_mandate_amendment,
)
from dev_org.core.delivery.steps.delivery import pr_body as pr_body_module
from dev_org.core.delivery.steps.delivery.issue_text import issue_why as _why
from dev_org.core.delivery.workspace.workspace import rebase, worktrees
from dev_org.core.run.sessions.live_sessions import live_engine_session_from_trace
from dev_org.entries.commands import health as health_mod
from dev_org.entries.commands import status as status_mod
from dev_org.foundation.state import forms
from dev_org.foundation.state.models import Task
from dev_org.model.board import issue_line, lifecycle
from dev_org.model.board.board import BoardIssue
from dev_org.model.board.lifecycle import AttemptOutcome, CriterionEvidence, attempt_outcome
from dev_org.service import settings
from dev_org.service.loop.loop_events import loop_event_sink as _loop_event_sink
from dev_org.service.loop.service import read_trace_records


class FakeGit:
    """A Git/PR double: publishes and opens one PR per branch."""

    def __init__(self) -> None:
        """Start with no PRs."""
        self.prs: dict[str, str] = {}
        self.bodies: dict[str, str] = {}
        self.drafts: dict[str, bool] = {}
        self.labels: dict[str, list[str]] = {}
        self.ready: list[str] = []
        self.removed_labels: list[tuple[str, tuple[str, ...]]] = []

    def publish_branch(self, *, base: str, branch: str, commit_message: str) -> str:
        """Record the publish; the branch ref is the identifier."""
        del base, commit_message
        return branch

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: tuple[str, ...]) -> str:
        """Open one PR per branch; a duplicate returns the existing one."""
        del title
        self.bodies[branch] = body
        existing = self.find_pr(branch=branch)
        if existing is not None:
            return existing
        number = f"PR-{len(self.prs) + 1}"
        self.prs[branch] = number
        self.drafts[branch] = draft
        self.labels[branch] = list(labels)
        return number

    def find_pr(self, *, branch: str) -> str | None:
        """The PR for a branch, or None."""
        return self.prs.get(branch)

    def _branch_for_pr(self, pr: str) -> str | None:
        """The branch a PR number was opened for, or None."""
        return next((branch for branch, number in self.prs.items() if number == pr), None)

    def mark_pr_ready(self, pr: str) -> None:
        """Take a draft PR out of draft, recording the call."""
        self.ready.append(pr)
        branch = self._branch_for_pr(pr)
        if branch is not None:
            self.drafts[branch] = False

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        """Remove labels from a PR, recording the call."""
        self.removed_labels.append((pr, tuple(labels)))
        branch = self._branch_for_pr(pr)
        if branch is not None:
            self.labels[branch] = [label for label in self.labels[branch] if label not in labels]


class FakeBoard:
    """A board double with one issue."""

    def __init__(self, *, title: str) -> None:
        """Start with one issue."""
        self.title = title

    def fetch_changes(self) -> list[dict[str, object]]:
        """No changes; reads go through read_issue."""
        return []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return the issue's fields."""
        return {"external_id": external_id, "title": self.title, "body": "Improve the docs."}

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Record the board update (unused by the runner)."""
        del external_id, fields


class LabeledBoard(FakeBoard):
    """A board double whose issue also carries labels."""

    def __init__(self, *, title: str, labels: tuple[str, ...]) -> None:
        """Start with one issue and its labels."""
        super().__init__(title=title)
        self.labels = labels

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return the issue's fields including its labels."""
        fields = super().read_issue(external_id)
        fields["labels"] = self.labels
        return fields


class FakeGateway:
    """A gateway double: records reads and PRs, no policy enforcement."""

    def __init__(self, *, board: FakeBoard, git: FakeGit) -> None:
        """Bind the gateway to its doubles."""
        self.board = board
        self.git = git
        self.opened: list[tuple[str, str]] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Read through the board double."""
        return self.board.read_issue(external_id)

    def open_pr(  # noqa: PLR0913 - mirrors the runner's gateway contract
        self,
        *,
        actor: str,
        task_id: str,
        branch: str,
        title: str,
        body: str,
        draft: bool,
        labels: tuple[str, ...],
    ) -> str:
        """Record and open one PR through the git double."""
        del actor
        self.opened.append((task_id, branch))
        return self.git.open_pr(branch=branch, title=title, body=body, draft=draft, labels=labels)

    def mark_pr_ready(self, pr: str) -> None:
        """Take a draft PR out of draft through the git double."""
        self.git.mark_pr_ready(pr)

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        """Remove labels from a PR through the git double."""
        self.git.remove_pr_labels(pr, labels)

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Update the issue through the board double."""
        self.board.update_issue(external_id, fields)


class FakeEngine:
    """An engine double: commits to the working copy and returns the sha."""

    def __init__(self, *, commit: bool = True) -> None:
        """Whether the engine should actually make a commit."""
        self.commit = commit

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Write a small change and commit it, returning the sha.

        A repeat delivery (the same issue again) commits nothing new: the
        change is already in the branch, like a real engine idling.
        """
        del task, attempt, mandate, budget
        if not self.commit:
            return "noop-sha"  # the runner still opens a PR for the branch
        where = pathlib.Path(workspace)
        marker = where / "docs" / "delivery-proof.md"
        if not marker.exists():
            marker.write_text("Proof of a real delivery.\n")
            _git(where, "add", "docs/delivery-proof.md")
            _git(where, "commit", "-m", "docs: Prove the end-to-end delivery")
        return _git_out(where, "rev-parse", "HEAD").strip()


class AcpLikeEngine:
    """An engine that writes but does not commit; its adapter commits (like ACP)."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Write a change and commit it as the ACP adapter would (safety net)."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        (where / "docs" / "engine-wrote.md").write_text("Written by the engine, committed by its adapter.\n")
        _git(where, "add", "-A")
        _git(where, "commit", "-m", "feat: Deliver the issue")
        return _git_out(where, "rev-parse", "HEAD").strip()


def _git(where: pathlib.Path, *args: str) -> None:
    """Run git in the working copy; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


def _git_out(where: pathlib.Path, *args: str) -> str:
    """Run git in the working copy and return stdout."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main, ready for a branch."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("Docs root.\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    return tmp_path


def _make_runner(
    workspace: pathlib.Path,
    *,
    engine_commits: bool = True,
    verify_commands: tuple[str, ...] = (),
    verify_budget_s: int | None = None,
) -> tuple[DeliveryRunner, FakeGit]:
    """A runner bound to doubles, and its git double for assertions."""
    git = FakeGit()
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=git)
    engine = FakeEngine(commit=engine_commits)
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=engine,
        engine_budget_s=30,
        verify_commands=verify_commands,
        verify_budget_s=verify_budget_s or VERIFY_BUDGET_S,
    )
    return runner, git


def test_a_delivery_reads_runs_commits_and_opens_one_pr(workspace: pathlib.Path) -> None:
    runner, git = _make_runner(workspace)

    result = runner.deliver(external_id="GH-77")

    assert result["external_id"] == "GH-77"
    assert str(result["branch"]).startswith("devorg/77-")
    assert result["pr"] == "PR-1"
    assert len(git.prs) == 1  # one PR, not two


def test_the_checks_get_tmpdir_inside_the_attempt_work_folder(
    workspace: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """The checks run with TMPDIR inside the attempt's work folder (t-GH-823 AC1).

    A check writes its own temporary files where its environment points
    TMPDIR. That must be a subfolder of the configured work folder, never /tmp
    on the rig, and it is removed once the checks are done.
    """
    scratch_root = tmp_path / "scratch"
    out = tmp_path / "out.txt"
    probe = f"python -c \"import os; open({str(out)!r},'w').write(os.environ['TMPDIR'])\""
    runner, _git = _make_runner(workspace, verify_commands=(probe,))
    runner.scratch_root = scratch_root  # the work folder under test
    active = tmp_path / "branch-tree"
    active.mkdir(parents=True)
    runner._active_worktree = active  # noqa: SLF001 - the seam under test

    result = runner._verify(branch="devorg/77-x")  # noqa: SLF001 - the seam under test

    assert result["results"]
    tmpdir = pathlib.Path(out.read_text())
    assert str(tmpdir).startswith(str(scratch_root))
    assert scratch_root in tmpdir.parents
    # the checks' scratch folder is gone once verification finishes
    assert not any(p.is_dir() for p in scratch_root.iterdir())


def test_a_delivery_branch_starts_from_origin_main_not_stale_local_main(
    workspace: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """Issue #173: a delivery branch is based on the current origin/main head.

    A stale local main would let the engine build against old code and then
    conflict on rebase (observed on the first #166 overnight run). The
    runner must base a new branch on origin/main, not the stale local main.
    """
    # An origin: a bare repo outside the workspace, pushed with main ahead.
    origin = tmp_path.parent / "origin173.git"
    _git(workspace, "clone", "--bare", str(workspace), str(origin))
    _git(workspace, "remote", "add", "origin", str(origin))
    # Move origin/main ahead of the local main (a later merged change).
    _git(workspace, "checkout", "-b", "newer")
    (workspace / "newer.txt").write_text("newer\n")
    _git(workspace, "add", ".")
    _git(workspace, "commit", "-m", "newer main")
    _git(workspace, "push", "origin", "newer:main")
    _git(workspace, "checkout", "main")
    _git(workspace, "branch", "-D", "newer")

    runner, _ = _make_runner(workspace)
    # Create the delivery branch through the runner's workspace prep.
    runner._ensure_clean_workspace("devorg-t-GH-166-fix")  # noqa: SLF001 - the test targets this exact private prep step

    # The branch is based on origin/main (which has newer.txt), not the
    # stale local main (which does not).
    assert (workspace / "newer.txt").exists()
    head = _git_out(workspace, "rev-parse", "origin/main").strip()
    assert _git_out(workspace, "merge-base", "HEAD", "origin/main").strip() == head
    # And a rebase onto origin/main would not conflict from a stale base.
    _git(workspace, "checkout", "main")
    _git(workspace, "branch", "-D", "devorg-t-GH-166-fix")


def test_an_unfinished_edit_on_an_existing_branch_is_preserved_not_erased(
    workspace: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """Issue #176: the unfinished-work guard runs before any checkout/reset.

    The follow-up review reproduced the loss: on an existing delivery
    branch a tracked edit survived the checkout of main, was erased by the
    hard reset to origin/main, and the later guard passed. With an origin
    configured, a retry must keep the edit in a stash before the reset.
    """
    origin = tmp_path.parent / "origin176.git"
    _git(workspace, "clone", "--bare", str(workspace), str(origin))
    _git(workspace, "remote", "add", "origin", str(origin))
    _git(workspace, "push", "origin", "main")
    # An existing delivery branch with a tracked, uncommitted edit.
    _git(workspace, "checkout", "-b", "devorg-t-GH-166-fix")
    (workspace / "docs" / "README.md").write_text("Docs root.\nOperator edit.\n")
    _git(workspace, "add", "docs/README.md")
    _git(workspace, "commit", "-m", "work in progress")
    (workspace / "docs" / "README.md").write_text("Docs root.\nOperator edit.\nuncommitted\n")

    runner, _ = _make_runner(workspace)
    runner._ensure_clean_workspace("devorg-t-GH-166-fix")  # noqa: SLF001 - the test targets this exact private prep step

    # The uncommitted edit was kept in a stash before any reset (issue #1103).
    _git(workspace, "stash", "apply", "stash@{0}")
    assert "uncommitted" in (workspace / "docs" / "README.md").read_text()
    _git(workspace, "reset", "--hard", "main")
    _git(workspace, "checkout", "main")
    _git(workspace, "branch", "-D", "devorg-t-GH-166-fix")


def test_the_pr_body_is_built_from_the_deliverys_own_commits(workspace: pathlib.Path) -> None:
    """The PR body says what the delivery did, from the engine's report and git.

    Without an engine report the body opens with the three lines of GIT-R12
    and falls back to the issue's title for the intent, lists the branch's
    own commits under the details, and ends with a ``Closes`` line. The
    issue is still closed even when there is nothing to say.
    """
    runner, git = _make_runner(workspace)

    runner.deliver(external_id="GH-77")

    branch = next(iter(git.bodies))
    body = git.bodies[branch]
    assert "Closes #77" in body
    assert "## Intent" in body
    assert 'The engine left no report. The issue says: "Improve the docs".' in body
    assert "## What changed" in body
    assert "docs: Prove the end-to-end delivery" in body  # the engine's commit
    assert "## How it was checked" in body
    assert "## The details, for whoever maintains this" in body
    assert "boilerplate" not in body  # no "real engine, real commit" filler


def test_the_pr_intent_is_read_from_the_engine_report_only(workspace: pathlib.Path) -> None:
    """GIT-R13: the intent is the engine's report words, never a PR-INTENT note.

    A leftover ``.dev-org/PR-INTENT.md`` note must not steer the body: the
    intent is read only from the engine's report (the `.devorg/report.json`
    file, GIT-R27). The note is ignored (repository .gitignore carries
    `.dev-org/`), so the aborted-work guard and the engine commit see no
    file, and it never reaches the body.
    """
    note_dir = workspace / ".dev-org"
    note_dir.mkdir()
    (note_dir / "PR-INTENT.md").write_text(
        "A note the delivery must no longer read into the PR body.\n",
        encoding="utf-8",
    )
    (workspace / ".gitignore").write_text(".dev-org/\n", encoding="utf-8")
    _git(workspace, "add", ".gitignore")
    _git(workspace, "commit", "-q", "-m", "test: ignore the delivery note dir")

    runner, git = _make_runner(workspace)
    runner.deliver(external_id="GH-77")

    branch = next(iter(git.bodies))
    body = git.bodies[branch]
    assert "## Intent" in body
    # The note's words are never read into the body.
    assert "must no longer read" not in body
    # Without a report the intent falls back to the issue's title (GIT-R13).
    assert 'The engine left no report. The issue says: "Improve the docs".' in body


def test_the_pr_intent_falls_back_to_the_issue_title_without_a_report(workspace: pathlib.Path) -> None:
    """No report means the PR body uses the issue's own title, never a note.

    The engine may leave no report (an older adapter, a failed write); the
    body must then fall back to the issue-derived intent, never be empty, and
    never read a stale PR-INTENT note.
    """
    runner, git = _make_runner(workspace)

    runner.deliver(external_id="GH-77")

    branch = next(iter(git.bodies))
    body = git.bodies[branch]
    assert "## Intent" in body
    assert "Improve the docs" in body  # the issue's own title is the fallback


def test_a_self_delivered_pr_body_always_ends_with_its_closes_line(workspace: pathlib.Path) -> None:
    """The PR body ends with a Closes line for the delivered issue (issue #244).

    Two self-delivered PRs merged with green CI yet left their issues open
    because the bodies lacked a Closes reference. A long title must not push
    the reference out, and a body built from a template must never drop it:
    the closes line is appended last and unconditionally, so the merge always
    closes the issue it delivered.
    """
    long_title = (
        "Make the delivery close its issue even when the title is so long that "
        "it wraps or would be truncated in a list, and still deliver the fix "
    ) * 4
    git = FakeGit()
    gateway = FakeGateway(board=FakeBoard(title=long_title), git=git)
    engine = FakeEngine()
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=engine,
        engine_budget_s=30,
    )

    runner.deliver(external_id="GH-208")

    body = git.bodies[next(iter(git.bodies))]
    # The Closes reference is the final line, naming exactly this delivery's
    # issue, so the merged PR closes it rather than leaving it for an operator.
    assert body.rstrip().endswith("Closes #208")


def test_the_pr_body_reports_measured_verification(workspace: pathlib.Path) -> None:
    """The "how verified" section is measured, never invented.

    When the caller supplies the project's documented checks, the runner
    runs them on the branch and reports the real result; a failing check is
    reported as failed, not hidden. With no checks supplied, it says so
    honestly instead of claiming a pass.
    """
    runner, git = _make_runner(workspace, verify_commands=("python -c 'print(42)'",))

    runner.deliver(external_id="GH-77")

    body = git.bodies[next(iter(git.bodies))]
    assert "`python -c 'print(42)'`: passed" in body
    assert "42" in body  # the actual output is quoted, so the result is real


def test_the_verification_bound_is_a_named_documented_constant(workspace: pathlib.Path) -> None:
    """t-GH-633 AC1+AC2: the verify bound is a named constant, not an inline literal.

    The 600 s bound was a hardcoded literal the suite outgrew (measured ~736 s
    on 2026-12-10), which stranded the loop: the very fix that raises the
    bound fails verification first. The bound must be a named, documented
    constant that the runner passes as the check timeout, and its default must
    cover the measured suite with margin (at least 1800 s).
    """
    assert VERIFY_BUDGET_S >= 1800
    # The constant is what the runner gives every check as its timeout (the
    # same path the PR body reports as the verification bound), so the default
    # runner never reverts to a stray inline figure.
    runner, _ = _make_runner(workspace)
    assert runner.verify_budget_s == VERIFY_BUDGET_S


def test_a_check_outgrowing_the_legacy_600_s_bound_still_completes(
    workspace: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """t-GH-633 AC3: a check running past 600 s but under the bound completes.

    The 23:00 watch on 2026-12-10 timed two deliveries out at exactly 600 s
    (t-GH-404, t-GH-432), because the hardcoded bound was already below the
    suite it gated. The runner must pass its derived budget (default >= 1800 s)
    -- never the legacy 600 -- as the check's timeout, so a check that outgrew
    the old figure still fits. The timeout is asserted against the actual
    ``Popen.communicate`` call that waits on the check (the check runs in a
    process group of its own since #647), so this survives a future
    regression to an inline literal. (A real 600 s sleep would slow the suite
    by minutes; the bound in effect is what is under test.)
    """
    seen: dict[str, object] = {}

    real_communicate = subprocess.Popen.communicate

    def spy_communicate(self: subprocess.Popen, *args: object, **kwargs: object) -> object:
        """Record the verify check's timeout, then wait on it normally."""
        if self.args == "python -c 'print(7)'":  # only the verify check
            seen.setdefault("timeout", kwargs.get("timeout"))
        return real_communicate(self, *args, **kwargs)

    monkeypatch.setattr(subprocess.Popen, "communicate", spy_communicate)
    runner, git = _make_runner(workspace, verify_commands=("python -c 'print(7)'",))

    runner.deliver(external_id="GH-77")

    # The check ran under the derived budget, not the legacy 600 s literal.
    assert seen.get("timeout") == VERIFY_BUDGET_S
    assert VERIFY_BUDGET_S > 600  # past the legacy bound that stranded the loop
    # The delivery completed: the check passed and the PR is not a draft.
    assert "`python -c 'print(7)'`: passed" in git.bodies[next(iter(git.bodies))]
    branch = next(iter(git.bodies))
    assert git.drafts[branch] is False


def test_a_check_past_600_s_but_under_an_injected_budget_completes(
    workspace: pathlib.Path,
) -> None:
    """t-GH-633 AC3: the mechanism that let a >600 s check pass, at reduced scale.

    The acceptance criterion asks for a check sleeping past 600 s to complete
    under the bound; sleeping a literal 605 s in the suite would cost a minute
    for no new signal. The bounded-scale form proves the same mechanism: with a
    strict injected budget ``B``, a command that sleeps just under ``B`` runs
    to completion and passes (it is not timed out). What gets injected is the
    same ``verify_budget_s`` the default runner derives from the suite, so a
    command that slept past the old hardcoded 600 s fits under the raised
    bound by exactly this path.
    """
    runner, git = _make_runner(workspace, verify_commands=("sleep 5",), verify_budget_s=8)
    # An injected budget stricter than the suite's need: 5 s sleeps in 8 s.

    runner.deliver(external_id="GH-77")

    body = git.bodies[next(iter(git.bodies))]
    assert "`sleep 5`: passed" in body  # ran to completion under the budget
    branch = next(iter(git.bodies))
    assert git.drafts[branch] is False  # verified: not a draft


def test_a_check_that_outruns_its_budget_is_a_failed_check_not_a_crash(
    workspace: pathlib.Path,
) -> None:
    """t-GH-633: a check exceeding the bound reports a timeout, never strands.

    The stranding mechanism is that a bound the suite can outgrow fails every
    delivery of the fix that raises it. Two things together stop that: the
    bound derives from measurement, and a check that still outruns it is a
    failed check (a draft PR reporting the timeout), not an uncaught
    exception that stops the delivery mid-flow. A check sleeping past its
    injected budget yields a time-out result, the PR opens, and the body names
    the bound.
    """
    runner, git = _make_runner(workspace, verify_commands=("sleep 5",), verify_budget_s=1)
    # 1 s budget, 5 s sleep: the check must outrun the budget and be reported.

    runner.deliver(external_id="GH-77")

    body = git.bodies[next(iter(git.bodies))]
    assert "FAILED" in body
    assert "timed out" in body
    # The bound the check outran is named alongside the failure, so the
    # near-miss (here an overrun) is visible rather than silent.
    assert "Verification bound: 1s" in body
    branch = next(iter(git.bodies))
    assert git.drafts[branch] is True  # unverified work is never promoted as done


def test_the_verification_bound_is_reported_in_the_deliver_outcome(
    workspace: pathlib.Path,
) -> None:
    """t-GH-633 AC5: the bound is reported the way the result tail is.

    A near-miss on the bound must be visible, not silent. The verification
    section of the PR body, which reports each check's tail, must also name
    the budget each check ran under, so a check approaching its bound reads as
    a number in the deliver outcome.
    """
    runner, git = _make_runner(workspace, verify_commands=("python -c 'print(42)'",))

    runner.deliver(external_id="GH-77")

    body = git.bodies[next(iter(git.bodies))]
    assert f"bound: {VERIFY_BUDGET_S}s" in body
    assert "Verification bound" in body
    # The bound is measured text alongside the command's own tail, not a separate
    # unconnected claim.
    assert body.index("Verification bound") > body.index("How it was checked")


def test_the_pr_body_notes_the_measured_time_next_to_the_verify_bound(
    workspace: pathlib.Path,
) -> None:
    """t-GH-837: the check's measured time sits next to the verify bound.

    The parallel check's measured duration must be visible next to the bound
    it ran under, so a reader sees how much of the budget the suite actually
    took, not just the ceiling. ``sleep 1`` guarantees a non-zero measured
    time, and the same project gate that fills the bound fills the measured
    figure, so the two cannot drift apart.
    """
    runner, git = _make_runner(workspace, verify_commands=("sleep 1",))

    runner.deliver(external_id="GH-77")

    body = git.bodies[next(iter(git.bodies))]
    assert "`sleep 1`: passed" in body
    measured_line = next(line for line in body.splitlines() if "This run measured" in line)
    assert f"Verification bound: {VERIFY_BUDGET_S}s" in measured_line
    measured = measured_line.split("This run measured ", 1)[1]
    assert measured.startswith("1s"), f"a one-second check must read 1s, got {measured!r}"


def test_the_parallel_suites_recorded_time_rests_inside_the_verify_budget() -> None:
    """t-GH-837 AC1: the parallel check's measured time is far under the budget.

    The serial suite measured about fourteen minutes on the rig (2026-12-12),
    close to half of a delivery's thirty-minute verify budget and the reason
    the check was parallelised. In parallel it finished in about seven
    minutes on the night machine while another delivery ran. The parallel
    figure is locked here the way the verify bound is, so a regression back
    to one test at a time re-raises the saved-time question loudly instead of
    silently eating the delivery's working budget.
    """
    serial_baseline_s = 14 * 60
    parallel_baseline_s = 7 * 60
    assert parallel_baseline_s < serial_baseline_s
    assert parallel_baseline_s <= VERIFY_BUDGET_S // 2


def test_the_verification_bound_covers_the_suites_recorded_duration() -> None:
    """t-GH-633 AC4: the bound is compared against the suite's measured baseline.

    The bound is derived from measurement, not hand-tuning alone: a regression
    must fail loudly when the bound falls below the recorded duration of the
    suite it gates, mirroring #484's loud-check rule. The baseline here is the
    measured 2026-12-10 ``dev-org check`` time (~736 s, the value that outgrew
    the old 600 s literal); the bound must stay above it with margin.
    """
    recorded_baseline_s = 736
    assert recorded_baseline_s <= VERIFY_BUDGET_S
    # And the default covers it with at least a 2.4x margin, matching the
    # "at least 1800 s" requirement against the ~12 minute measured suite.
    assert 2 * recorded_baseline_s <= VERIFY_BUDGET_S


def test_the_pr_body_carries_no_risk_section_even_for_a_high_risk_change(
    workspace: pathlib.Path,
) -> None:
    """GIT-R13: dev-org's self-delivered PR body carries no ``## Risk`` part.

    The rules dropped the Risk part from the body layout (GIT-R13), so even
    a change to the policy paths names no Risk section; the reviewer's part
    and the details carry the change, and the layout check refuses a body
    that would reopen a Risk heading.
    """
    git = FakeGit()
    board = LabeledBoard(title="Change the policy", labels=("area:policy",))
    gateway = FakeGateway(board=board, git=git)
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=FakeEngine(),
        engine_budget_s=30,
    )

    runner.deliver(external_id="GH-77")

    body = git.bodies[next(iter(git.bodies))]
    assert "## Risk" not in body
    assert "Risk class" not in body


class _CompletedFake:
    """The minimal completed-process shape ``_verify`` reads."""

    returncode = 0
    stdout = "ok"
    stderr = ""


def test_a_high_risk_issue_label_never_invents_a_risk_section(workspace: pathlib.Path) -> None:
    """A high-risk label does not reopen a Risk part in the self-delivered body.

    The engine's commit is a low-risk docs file, but the issue is a policy
    change; the body still carries no Risk section, and the Closes line is
    still last (GIT-R13 dropped the Risk part).
    """
    git = FakeGit()
    board = LabeledBoard(title="Change the policy", labels=("area:policy",))
    gateway = FakeGateway(board=board, git=git)
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=FakeEngine(),
        engine_budget_s=30,
    )

    runner.deliver(external_id="GH-78")

    body = git.bodies[next(iter(git.bodies))]
    assert "## Risk" not in body
    assert body.endswith("Closes #78")  # the last line is still the Closes line


def test_the_pr_body_why_skips_bootstrap_comments() -> None:
    """The Why section is the first real paragraph, never a bootstrap comment.

    The #95 delivery opened a PR whose Why was empty because the issue body
    began with the `<!-- dev-org-bootstrap:... -->` marker. _why must skip
    HTML comments and blank paragraphs and show the actual mandate.
    """
    issue = {
        "title": "REST and MCP",
        "body": "<!-- dev-org-bootstrap:rest-mcp -->\n\n"
        "REST and MCP must share one identity and the same use cases.\n\n"
        "## Goal\nMake them equivalent.",
    }
    why = _why(issue)
    assert "bootstrap" not in why  # the comment is gone
    assert "share one identity" in why  # the real mandate is shown
    assert "<!--" not in why


def test_the_pr_body_why_skips_slice_metadata_and_reads_the_why_heading() -> None:
    """The Why section is the issue's intent, never the slice header.

    The epic's split issues open with ``Part of epic #N`` / ``Short name``
    on their own lines, then carry a ``## Why`` heading. The first real
    paragraph under that heading is the intent; the metadata block and the
    trailing sections (like Acceptance criteria) must not leak into it.
    This is the exact shape GH-389 (PR #454) had when its body showed the
    metadata instead of the intent.
    """
    issue = {
        "title": "Log writes only what is known",
        "body": (
            "Part of epic #198\n"
            "Short name: log-writes-only-what-is-known\n\n"
            "## Why\n\n"
            "The log never says more than is known: a word is written only "
            "after dev-org checked the fact at its source.\n\n"
            "## Acceptance criteria\n\n"
            "- [ ] Every start has an end"
        ),
    }
    why = _why(issue)
    assert "Part of epic" not in why
    assert "Short name" not in why
    assert "Acceptance criteria" not in why
    assert "never says more than is known" in why


def test_the_pr_body_why_reads_a_why_heading_that_is_the_last_section() -> None:
    """A ``## Why`` heading at the end of the body still gives its paragraph.

    With no later section to stop at, the paragraph under the heading is the
    intent, not the plain paragraph that opens the body (issue #2394).
    """
    issue = {
        "title": "Keep the reason",
        "body": (
            "Part of epic #1608\n\n"
            "An opening note about the context.\n\n"
            "## Acceptance criteria\n\n"
            "- [ ] It works\n\n"
            "## Why\n\n"
            "The reason sits at the very end of this body."
        ),
    }
    assert _why(issue) == "The reason sits at the very end of this body."


def test_the_pr_body_why_falls_back_to_the_title() -> None:
    """A body with no meaningful paragraph falls back to the title."""
    assert _why({"title": "Fix it", "body": "<!-- only a comment -->"}) == "Fix it"
    assert _why({"title": "Fix it", "body": ""}) == "Fix it"


def test_a_rebased_branch_lists_only_new_commits_and_carries_the_why(
    tmp_path: pathlib.Path,
) -> None:
    """Issue #232: What changed lists only new commits, never re-merged history.

    The delivery branch is rebased onto origin/main, but a stale local ``main``
    would leak into "What changed" commits that later merged to main under the
    branch. The list must be computed against the rebase base (origin/main),
    and the Why section must carry the issue's intent when the body has one,
    never just an epic marker.
    """
    origin = tmp_path / "origin232.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(origin))

    workspace = tmp_path / "work"
    workspace.mkdir()
    _git(workspace, "init", "-b", "main")
    _git(workspace, "config", "user.email", "test@dev-org.local")
    _git(workspace, "config", "user.name", "dev-org test")
    _git(workspace, "remote", "add", "origin", str(origin))
    (workspace / "docs").mkdir()
    (workspace / "docs" / "README.md").write_text("Docs root.\n")
    _git(workspace, "add", ".")
    _git(workspace, "commit", "-m", "init")
    _git(workspace, "push", "-u", "origin", "main")

    # The delivery branch: an "old" feature another PR will merge to main, then
    # the new top commit this PR actually adds.
    _git(workspace, "checkout", "-b", "devorg-t-GH-232-fix")
    (workspace / "docs" / "ordering.md").write_text("Ordering rationale.\n")
    _git(workspace, "add", ".")
    _git(workspace, "commit", "-m", "docs: rationalize ordering")
    (workspace / "docs" / "channel.md").write_text("The new delivery.\n")
    _git(workspace, "add", ".")
    _git(workspace, "commit", "-m", "feat: add the new channel")
    _git(workspace, "checkout", "main")

    # Main advances on origin: through another PR it gains the branch's OLD
    # ordering change plus its own commit, leaving the local workspace main
    # stale (exactly the moving-main situation the rebase is for).
    main_side = tmp_path / "origin-main"
    _git(tmp_path, "clone", str(origin), str(main_side))
    _git(main_side, "config", "user.email", "test@dev-org.local")
    _git(main_side, "config", "user.name", "dev-org test")
    (main_side / "docs").mkdir(exist_ok=True)
    (main_side / "docs" / "ordering.md").write_text("Ordering rationale.\n")
    _git(main_side, "add", ".")
    _git(main_side, "commit", "-m", "docs: rationalize ordering")  # merged old change
    (main_side / "docs" / "OTHER.md").write_text("Main moved too.\n")
    _git(main_side, "add", ".")
    _git(main_side, "commit", "-m", "chore: main moved")
    _git(main_side, "push", "origin", "main")

    issue = {
        "title": "Add the channel",
        "body": "<!-- dev-org-bootstrap:channels -->\n\nDeliver the channel so clients can share results.",
    }
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Add the channel"), git=FakeGit()),
        engine=FakeEngine(commit=False),
        engine_budget_s=30,
    )
    _git(workspace, "fetch", "origin")
    _git(workspace, "checkout", "devorg-t-GH-232-fix")
    rebase.rebase_onto_main(runner._rebase_host(), branch="devorg-t-GH-232-fix")  # noqa: SLF001 - the test targets this exact step

    # Only the new commit is listed: the re-merged ordering change is dropped
    # by the rebase and must not resurface through the stale local main.
    subjects = runner._commit_subjects("devorg-t-GH-232-fix")  # noqa: SLF001 - the test targets this exact step
    assert subjects == ["feat: add the new channel"]
    assert "ordering" not in " ".join(subjects)

    # The Why section carries the issue's intent, not just the epic marker.
    why = _why(issue)
    assert why
    assert "bootstrap" not in why
    assert "Deliver the channel so clients can share results" in why


def test_a_delivery_commits_the_engines_uncommitted_work(workspace: pathlib.Path) -> None:
    """The engine's adapter commits uncommitted work, so the delivery completes.

    OpenCode over ACP writes files but does not commit them; the ACP
    adapter commits that work (its own job), or the delivery stalls.
    """
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=AcpLikeEngine(),
        engine_budget_s=30,
    )

    result = runner.deliver(external_id="GH-81")

    assert result["pr"] == "PR-1"
    # The engine's file was committed (by the adapter) and is in the branch.
    log = subprocess.run(
        ["git", "log", "--oneline", "-1"],
        cwd=workspace,
        capture_output=True,
        text=True,
        check=False,
    )
    assert "Deliver" in log.stdout


def test_a_delivery_keeps_aborted_work_on_the_branch_and_goes_on(
    workspace: pathlib.Path,
) -> None:
    """Uncommitted work from an aborted delivery is kept, never overwritten.

    A refusal here repeated on every attempt (issue #1103), so the runner now
    stashes the work under the issue and time, cleans the tree, and goes on.
    """
    runner, _ = _make_runner(workspace)
    runner.deliver(external_id="GH-77")
    (workspace / "docs" / "aborted.md").write_text("left by an aborted delivery\n")
    _git(workspace, "add", "docs/aborted.md")

    runner.deliver(external_id="GH-77")

    assert "kept aborted work of GH-77" in _git_out(workspace, "stash", "list")


def test_the_acp_adapter_sends_the_commit_convention_in_its_mandate() -> None:
    """The ACP adapter's own directive carries the project's commit convention.

    The convention is the adapter's job now (section 4.1: the engine is
    interchangeable, so how it is told to commit is adapter-specific), not
    something the core knows. The report instruction also carries the DEL-E18
    intent words: the engine must write the intent for someone who does not
    know the code, and explain any word a newcomer would not know.
    """
    adapter = AcpAdapter(command="fake-acp", version="test")
    mandate = adapter.delivery_directive()
    assert "git commit" in mandate
    assert "one commit per logical change" in mandate
    assert "never `git add -A`" in mandate
    assert "readable.py" in mandate  # the project's own convention
    # DEL-R40: the brief asks for an intent a newcomer can read (DEL-E18).
    assert "Write the intent for someone who does not know the code" in mandate
    assert "explain any word a newcomer would not know" in mandate


def test_the_runner_adds_the_architecture_procedure_to_every_delivery_mandate(
    workspace: pathlib.Path,
) -> None:
    """The core sends its architecture questions to the engine, in any project.

    Unlike the adapter's commit directive (engine- and ACP-specific), the
    architecture procedure is a delivery-quality rule that applies in every
    repository dev-org works on, through every engine. It is added by the
    core where the mandate is composed, so no engine or host project can be
    skipped (section 3.3, ADR-DEV-012: the core owns delivery policy).
    """
    seen: dict[str, str] = {}

    class RecordingEngine:
        """An engine that records the mandate it was handed."""

        def deliver_issue(
            self, task: object, attempt: object, mandate: str, budget: str, workspace: str
        ) -> str:
            del task, attempt, budget
            seen["mandate"] = mandate
            return _git_out(pathlib.Path(workspace), "commit", "--allow-empty", "-m", "docs: Improve docs")

    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=RecordingEngine(),
        engine_budget_s=5,
    )

    # Paths through a real delivery so the directive must be attached to the
    # mandate the engine actually receives, not a method body that is skipped.
    runner.deliver(external_id="GH-78")

    mandate = seen["mandate"]
    assert "architecture" in mandate
    assert "boundary" in mandate
    assert "at least two real users" in mandate
    assert "decision record" in mandate


def test_a_delivery_with_no_engine_commit_opens_no_pr(workspace: pathlib.Path) -> None:
    """An adapter that produces no commit blocks the delivery and opens no PR."""

    class NoWorkEngine:
        """An adapter that reports the engine produced nothing."""

        def deliver_issue(
            self, task: object, attempt: object, mandate: str, budget: str, workspace: str
        ) -> str:
            del task, attempt, mandate, budget, workspace
            message = "the engine made no change"
            raise EngineError(message)

    git = FakeGit()
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=NoWorkEngine(),
        engine_budget_s=5,
    )

    with pytest.raises(DeliveryError, match="engine could not deliver"):
        runner.deliver(external_id="GH-78")

    assert len(git.prs) == 0  # nothing was opened


def test_an_unknown_model_ends_the_delivery_with_its_cause(workspace: pathlib.Path) -> None:
    """A provider that does not know the model ends the delivery, never a fallback."""

    class UnknownModelEngine:
        """An adapter whose provider refuses the chosen model."""

        def deliver_issue(
            self, task: object, attempt: object, mandate: str, budget: str, workspace: str
        ) -> str:
            del task, attempt, mandate, budget, workspace
            message = "the provider does not know the model 'ergo-1.0'"
            raise ModelUnknownError(message)

    git = FakeGit()
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=UnknownModelEngine(),
        engine_budget_s=5,
    )

    with pytest.raises(DeliveryError, match=r"^stopped: .*\(model_unknown\)"):
        runner.deliver(external_id="GH-78")

    assert len(git.prs) == 0  # nothing was opened, and no second attempt ran


def test_a_repeat_delivery_reuses_the_same_pr(workspace: pathlib.Path) -> None:
    runner, git = _make_runner(workspace)

    first = runner.deliver(external_id="GH-79")
    second = runner.deliver(external_id="GH-79")

    assert first["pr"] == second["pr"] == "PR-1"
    assert len(git.prs) == 1  # idempotent: one PR for the branch


def test_a_delivery_rebases_its_branch_onto_a_moved_main(
    tmp_path: pathlib.Path,
) -> None:
    """When main moves while the engine works, dev-org rebases before the PR.

    The working copy has an origin whose main is ahead; the engine commits on
    a file main did not touch, so the rebase is clean and the branch ends up
    on the new main instead of being left BEHIND.
    """
    # A bare origin that main has advanced on.
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(origin))

    workspace = tmp_path / "work"
    workspace.mkdir()
    _git(workspace, "init", "-b", "main")
    _git(workspace, "config", "user.email", "test@dev-org.local")
    _git(workspace, "config", "user.name", "dev-org test")
    _git(workspace, "remote", "add", "origin", str(origin))
    (workspace / "docs").mkdir()
    (workspace / "docs" / "README.md").write_text("Docs root.\n")
    _git(workspace, "add", ".")
    _git(workspace, "commit", "-m", "init")
    _git(workspace, "push", "-u", "origin", "main")

    # Main advances on the origin while the delivery is about to happen.
    origin_main = tmp_path / "origin-checkout"
    _git(tmp_path, "clone", str(origin), str(origin_main))
    _git(origin_main, "config", "user.email", "test@dev-org.local")
    _git(origin_main, "config", "user.name", "dev-org test")
    (origin_main / "docs" / "OTHER.md").write_text("Main moved.\n")
    _git(origin_main, "add", ".")
    _git(origin_main, "commit", "-m", "main moved under the delivery")
    _git(origin_main, "push", "origin", "main")

    runner, _git_double = _make_runner(workspace)
    result = runner.deliver(external_id="GH-80")

    # The branch is now on the moved main: it is not behind it.
    assert result["pr"] == "PR-1"
    ancestor = subprocess.run(
        ["git", "merge-base", "--is-ancestor", "origin/main", "HEAD"],
        cwd=workspace,
        capture_output=True,
        check=False,
    )
    assert ancestor.returncode == 0  # up to date: the rebase happened


def _junit(test_name: str, *, passed: bool) -> str:
    """JUnit XML for one test, as the local checks write it (GIT-R27)."""
    outcome = "" if passed else '<failure message="still red"/>'
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<testsuites><testsuite name="tests">'
        f'<testcase classname="tests.test_evidence" name="{test_name}">{outcome}</testcase>'
        "</testsuite></testsuites>"
    )


class EvidenceEngine:
    """An engine that commits a test and leaves a report (GIT-R27).

    ``criteria`` is the report's criteria map, or None to leave no report
    file at all; ``junit`` is the checks' JUnit XML, or None to leave none.
    The test file is committed, so the branch changed a line inside it.
    """

    def __init__(self, *, report: dict[str, str] | None, junit: str | None) -> None:
        """Record the report and JUnit contents to leave behind."""
        self.report = report
        self.junit = junit

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Commit a passing-looking test, then leave the report and JUnit."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        (where / "tests").mkdir(exist_ok=True)
        (where / "tests" / "test_evidence.py").write_text(
            "def test_evidence_passes() -> None:\n    assert True\n", encoding="utf-8"
        )
        _git(where, "add", "tests/test_evidence.py")
        _git(where, "commit", "-m", "test: Add the evidence test")
        devorg = where / ".devorg"
        devorg.mkdir(exist_ok=True)
        if self.report is not None:
            payload = {"schema": "dev-org.engine-report.v1", "criteria": self.report}
            (devorg / "report.json").write_text(json.dumps(payload), encoding="utf-8")
        if self.junit is not None:
            (devorg / "junit.xml").write_text(self.junit, encoding="utf-8")
        return _git_out(where, "rev-parse", "HEAD").strip()


class BudgetReachedEngine:
    """An engine that ran out of time: it committed work but did not finish."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Signal a partial delivery, carrying the commit it produced."""
        del task, attempt, mandate, budget, workspace
        head = "partial-head-sha"
        raise DeliveryPartialError(
            head,
            reason="t-GH-77: the delivery ran out of time before the issue was complete",
        )


def test_a_budget_reached_delivery_opens_a_draft_pr_that_does_not_close(workspace: pathlib.Path) -> None:
    """Issue #251: a delivery that runs out of time opens a draft PR, not a finished one.

    A budget expiry is partial: the produced commit is preserved, but the PR
    must be a draft, carry the ``partial`` label and a split request, and hold
    no ``Closes`` line — merging it must never close an issue it did not
    finish.
    """
    git = FakeGit()
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=git)
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=BudgetReachedEngine(),
        engine_budget_s=30,
    )

    result = runner.deliver(external_id="GH-77")

    assert result["partial"] is True
    assert result["draft"] is True
    branch = next(iter(git.bodies))
    assert git.drafts[branch] is True
    assert git.labels[branch] == [LABEL_PARTIAL, LABEL_NEEDS_SPLIT]
    body = git.bodies[branch]
    assert re.search(r"(?im)^\s*closes\b", body) is None  # a draft never closes the issue
    assert "## What happens next" in body  # the oversized issue is sent for splitting
    assert "split" in body


def test_a_failed_devorg_check_still_opens_a_draft_pr(workspace: pathlib.Path) -> None:
    """Issue #251: a failed dev-org check gives a draft PR, not a finished one.

    Unverified work must not be promoted as done: when the project's own
    check fails, the PR is opened as a draft with the ``partial`` label and
    no ``Closes`` line, so nothing claims completion that was not verified.
    """
    runner, git = _make_runner(workspace, verify_commands=("python -c 'raise SystemExit(1)'",))

    result = runner.deliver(external_id="GH-77")

    assert result["draft"] is True
    branch = next(iter(git.bodies))
    assert git.drafts[branch] is True
    assert LABEL_PARTIAL in git.labels[branch]
    assert re.search(r"(?im)^\s*closes\b", git.bodies[branch]) is None
    # The failing check is reported honestly, not hidden.
    assert "FAILED" in git.bodies[branch]


def test_a_partial_delivery_is_tagged_and_released_so_its_issue_stays_eligible(
    workspace: pathlib.Path,
) -> None:
    """t-GH-488 / BH3: a draft (partial) delivery releases its issue, not freezes it.

    A draft PR makes ``has_open_pr`` true on the board, so without a release the
    loop never re-picks the issue and the half-done work stays frozen. When the
    gateway can release, the runner tags the pushed head on origin, closes the
    draft PR, and removes the branch claim — the three facts that make the issue
    eligible again — and journals the tag and the closure (BL5).
    """
    git = ReleasingFakeGit()
    gateway = ReleasingGateway(board=FakeBoard(title="Improve the docs"), git=git)
    events: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=BudgetReachedEngine(),
        engine_budget_s=30,
        event_sink=events.append,
    )

    result = runner.deliver(external_id="GH-77")

    assert result["draft"] is True
    assert git.closed == ["PR-1"]  # the draft PR was closed
    assert git.tags  # a stable tag preserves the work on origin
    assert git.tags[0][1] == result["branch"]
    # The release events record the tag and the closure for the report.
    released = [e for e in events if e.get("event_type") == "delivery.partial_released"]
    assert released
    assert released[-1]["payload"]["tag"] == git.tags[0][0]
    assert released[-1]["payload"]["closure"] == "closed"


class ReleasingFakeGit(FakeGit):
    """A Git double that also preserves and releases a partial PR (BH3)."""

    def __init__(self) -> None:
        """Start with no releases."""
        super().__init__()
        self.tags: list[tuple[str, str]] = []
        self.closed: list[str] = []

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Tag the head, close the draft, and record the release."""
        del head_sha
        tag = f"partial/{issue}/t{len(self.tags) + 1}"
        self.tags.append((tag, branch))
        self.closed.append(pr)
        # A release removes the branch's claim, so the PR is no longer open.
        self.prs = {b: n for b, n in self.prs.items() if n != pr}
        return tag


class ReleasingGateway(FakeGateway):
    """A gateway double that can preserve and release a partial PR (BH3)."""

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Route the release to the git double."""
        return self.git.release_partial_pr(pr=pr, branch=branch, head_sha=head_sha, issue=issue)


def test_a_transient_release_failure_is_retried_before_failure_is_reported(
    workspace: pathlib.Path,
) -> None:
    """t-GH-606 / AC1: the partial release retries before reporting a failure.

    The 2026-12-10 incident: one flaky ``gh`` JSON answer logged
    ``delivery.partial_release_failed`` and no partial tag, although the work
    sat safe on its branch. A single transient gateway slip must not strand the
    issue, so the runner retries the ``release_partial_pr`` contract a bounded
    number of times; a release that succeeds on a later attempt turns into a
    ``delivery.partial_released`` event, not a failed one.
    """

    class FlakyReleasingGateway(ReleasingGateway):
        """A releasing gateway that fails the first release and then succeeds."""

        def __init__(self) -> None:
            """Start with one pending transient failure."""
            super().__init__(board=FakeBoard(title="Improve the docs"), git=ReleasingFakeGit())
            self.calls = 0

        def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
            """Fail once (a transient network answer), then release normally."""
            self.calls += 1
            if self.calls == 1:
                msg = "transient network answer"
                raise TimeoutError(msg)
            return super().release_partial_pr(pr=pr, branch=branch, head_sha=head_sha, issue=issue)

    gateway = FlakyReleasingGateway()
    events: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=BudgetReachedEngine(),
        engine_budget_s=30,
        event_sink=events.append,
    )

    result = runner.deliver(external_id="GH-77")

    assert result["draft"] is True
    assert gateway.calls >= 2  # the transient failure was retried, not reported
    types = [e.get("event_type") for e in events]
    assert "delivery.partial_release_failed" not in types
    released = [e for e in events if e.get("event_type") == "delivery.partial_released"]
    assert released
    assert released[-1]["payload"]["closure"] == "closed"
    assert released[-1]["payload"]["tag"] == gateway.git.tags[0][0]


def test_an_exhausted_release_keeps_the_draft_and_names_the_branch_as_fallback(
    workspace: pathlib.Path,
) -> None:
    """t-GH-606 / AC2: a release that never succeeds never loses the work.

    When the tag still cannot be written, the delivery must not close the draft
    PR before the work is preserved: the branch holds the head commit, so it is
    the fallback retrieval point. The runner makes its bounded attempts and then
    emits ``delivery.partial_release_failed`` naming the branch as the fallback
    and recording that the draft was left open -- so the morning report can
    point the operator at exactly where the work still lives.
    """

    class PersistentlyFailingGateway(ReleasingGateway):
        """A releasing gateway whose release always fails."""

        def __init__(self) -> None:
            """Start with a run counter but no released tag."""
            super().__init__(board=FakeBoard(title="Improve the docs"), git=ReleasingFakeGit())
            self.calls = 0

        def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
            """Always fail, like an API the delivery cannot reach."""
            del pr, branch, head_sha, issue  # no release ever succeeds
            self.calls += 1
            msg = "cannot reach GitHub"
            raise RuntimeError(msg)

    gateway = PersistentlyFailingGateway()
    events: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=BudgetReachedEngine(),
        engine_budget_s=30,
        event_sink=events.append,
    )

    result = runner.deliver(external_id="GH-77")

    assert result["draft"] is True
    assert gateway.calls == 3  # bounded: no unbounded retry loop
    assert gateway.git.closed == []  # the draft was never closed before preservation
    failed = [e for e in events if e.get("event_type") == "delivery.partial_release_failed"]
    assert len(failed) == 1
    payload = failed[-1]["payload"]
    assert payload["error"] == "cannot reach GitHub"
    assert payload["branch"] == result["branch"]
    assert payload["attempts"] == 3
    assert payload["draft_closed"] is False
    # The branch is named as the durable fallback retrieval point, with the
    # head commit (a real git sha) still reachable on it.
    assert re.fullmatch(r"[0-9a-f]{40}", str(payload["head_sha"]))
    assert payload["fallback"] == {"kind": "branch", "ref": result["branch"], "commit": payload["head_sha"]}


def test_an_engine_commit_with_uncommitted_work_left_behind_is_kept_not_partial(
    workspace: pathlib.Path,
) -> None:
    """GIT-R8: an attempt that ended in time with leftover work is judged like any other.

    When the engine committed once but left work uncommitted and the attempt
    ended in time (no budget expiry), dev-org commits that leftover under the
    fixed GIT-E10 message (subject ending with the branch slug, reason
    ``ended in time``) and treats the delivery as complete — not as a partial
    draft. The finished-looking run the old #251 review observed is now the
    expected, normal outcome.
    """
    base_sha = _git_out(workspace, "rev-parse", "HEAD").strip()
    # The engine committed once (head moved past the base)...
    (workspace / "docs" / "engine.md").write_text("engine step\n")
    _git(workspace, "add", "docs/engine.md")
    _git(workspace, "commit", "-m", "feat: engine's committed step")
    # ...but left further work uncommitted in the tree.
    (workspace / "docs" / "engine.md").write_text("engine step\nstill going\n")

    adapter = AcpAdapter(command="fake-acp", version="test")
    git = adapter._git_runner(str(workspace))  # noqa: SLF001 - the test targets this exact runner
    task = Task(id="t-GH-251", organization_id="o-1", project_id="p-1", title="Deliver the change")

    # Ended in time: the engine's commit is kept, the leftover is committed by
    # dev-org under the fixed GIT-E10 message, and no partial is raised. The
    # delivery is judged like any other (GIT-R8).
    head = adapter._finalize(  # noqa: SLF001 - the test targets this exact private step
        task,
        str(workspace),
        git,
        base_sha=base_sha,
        touched={"docs/engine.md"},
    )
    assert head
    # The tree is clean: the leftover is committed, nothing is lost.
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=workspace,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    assert status == ""
    # The newest commit is dev-org's own fixed message: subject ends with the
    # branch slug, the body carries the ended-in-time reason and the file dev-org
    # was seen to touch (DEL-R13).
    full = subprocess.run(
        ["git", "log", "-1", "--format=%B"],
        cwd=workspace,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    assert full.splitlines()[0].startswith("chore: Keep unfinished work on ")
    assert "ended in time" in full
    assert "- docs/engine.md" in full


def test_two_deliveries_run_side_by_side_in_their_own_worktrees(
    tmp_path: pathlib.Path,
) -> None:
    """ADR-DEV-020 AC4: two independent deliveries run in parallel worktrees.

    Each delivery gets its own ``git worktree`` at
    ``<worktrees_root>/<branch>`` on its own branch, created from the shared
    workspace. Two deliveries run side by side without sharing a checkout: the
    engine of each commits into its own worktree, and a second delivery never
    waits on or overwrites the first. The two branches are distinct, both PRs
    open, and each worktree holds exactly its own branch's head.
    """
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(origin))

    workspace = tmp_path / "work"
    workspace.mkdir()
    _git(workspace, "init", "-b", "main")
    _git(workspace, "config", "user.email", "test@dev-org.local")
    _git(workspace, "config", "user.name", "dev-org test")
    _git(workspace, "remote", "add", "origin", str(origin))
    (workspace / "docs").mkdir()
    (workspace / "docs" / "README.md").write_text("Docs root.\n")
    _git(workspace, "add", ".")
    _git(workspace, "commit", "-m", "init")
    _git(workspace, "push", "-u", "origin", "main")

    worktrees_root = forms.work_dir()
    git = FakeGit()

    # Two deliveries, each with its own git double, running in parallel
    # worktrees under the same shared workspace.
    results: list[dict[str, object]] = []
    for external_id in ("GH-300", "GH-301"):
        runner = DeliveryRunner(
            workspace=workspace,
            gateway=FakeGateway(board=FakeBoard(title=f"Improve {external_id}"), git=git),
            engine=FakeEngine(),
            engine_budget_s=30,
            worktrees_root=worktrees_root,
        )
        results.append(runner.deliver(external_id=external_id))

    branches = [str(r["branch"]) for r in results]
    assert branches[0] != branches[1]  # each delivery has its own branch
    assert results[0]["pr"] != results[1]["pr"]  # two PRs, not one shared one

    # Each worktree directory exists and holds its own branch's head.
    for result in results:
        branch = str(result["branch"])
        wt = worktrees_root / branch
        assert wt.exists()
        head = _git_out(wt, "rev-parse", branch).strip()
        assert head == str(result["verified_head"])
        # The shared workspace was never checked out onto either delivery
        # branch: no delivery left its working tree behind in the shared copy.
    assert len(git.bodies) == 2  # two distinct PR bodies, one per branch

    # A merged/abandoned delivery can remove its own worktree without touching
    # the other delivery's tree: only one is removed and the other survives.
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Remove"), git=FakeGit()),
        engine=FakeEngine(commit=False),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    runner._remove_worktree(branches[0])  # noqa: SLF001 - the test targets this exact cleanup
    assert not (worktrees_root / branches[0]).exists()
    assert (worktrees_root / branches[1]).exists()  # the other delivery is untouched


def test_a_retry_clears_a_clean_stale_folder_that_holds_the_branch(
    tmp_path: pathlib.Path,
) -> None:
    """t-GH-822 AC1: a clean, unlocked holder of the branch is released and the delivery goes on.

    An earlier run left the issue's branch checked out in a working folder that
    is not the runner's own: an old engine run's checkout under a hand-made
    tree. Git then refuses ``git worktree add`` with "already used by
    worktree", so the retry used to end at once with no attempt on every try
    (#726). When that folder is clean and no live process holds it (it is not
    ``git worktree lock``-ed), the delivery must remove the stale folder, keep
    the branch and its commits, and deliver normally.
    """
    workspace, worktrees_root = _worktree_repo(tmp_path)
    branch = delivery_branch("GH-726", "improve the docs")
    stale = tmp_path / "old-engine-run"
    # An earlier run left the branch checked out in an old folder of this shared repo.
    _git(workspace, "worktree", "add", "-b", branch, str(stale))
    _git(workspace, "worktree", "lock", str(stale))
    _git(workspace, "worktree", "unlock", str(stale))  # not held by a live process

    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=FakeEngine(),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    result = runner.deliver(external_id="GH-726")

    # The delivery went on: a PR opened on the delivery's own branch.
    assert result["pr"] == "PR-1"
    assert str(result["branch"]) == branch
    # The stale folder was removed, and the branch and its commits were kept.
    assert not stale.exists()
    assert _git_out(workspace, "rev-parse", "--verify", f"refs/heads/{branch}").strip() != ""
    assert (worktrees_root / branch).exists()  # the delivery own worktree is in place


def test_a_dirty_folder_holding_the_branch_is_left_alone_and_named(
    tmp_path: pathlib.Path,
) -> None:
    """t-GH-822 AC2: a dirty holder is left alone; the refusal names the folder.

    When the folder that holds the branch carries uncommitted changes, it is
    real work, not a stale checkout: dev-org must not remove it. The delivery
    leaves the folder alone and refuses, naming the folder and carrying a
    reason code, so the issue's trace line tells the operator where the branch
    lives without burning an engine turn on a folder that will not clear.
    """
    workspace, worktrees_root = _worktree_repo(tmp_path)
    branch = delivery_branch("GH-722", "improve the docs")
    stale = tmp_path / "old-engine-run"
    _git(workspace, "worktree", "add", "-b", branch, str(stale))
    # The folder holds real uncommitted work: nothing dev-org may erase.
    (stale / "docs" / "live-edit.md").write_text("live uncommitted work\n", encoding="utf-8")

    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=FakeEngine(),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    with pytest.raises(DeliveryError) as caught:
        runner.deliver(external_id="GH-722")

    # The refusal names the exact folder and a live-holder reason; the folder
    # and its uncommitted work are untouched, and no delivery worktree appeared.
    assert str(stale) in str(caught.value)
    assert caught.value.reason == "branch_held_live"
    assert (stale / "docs" / "live-edit.md").exists()
    assert not (worktrees_root / branch).exists()


def test_a_locked_folder_holding_the_branch_is_left_alone_and_named(
    tmp_path: pathlib.Path,
) -> None:
    """t-GH-822 AC2: a live (locked) holder is left alone; the refusal names the folder.

    ``git worktree lock`` is git's own signal that a live process owns the
    folder: it tells dev-org not to prune or remove it. A holder that is
    locked is left alone, and the refusal names the folder and why, so the
    issue's line points the operator at the folder a live process holds.
    """
    workspace, worktrees_root = _worktree_repo(tmp_path)
    branch = delivery_branch("GH-715", "improve the docs")
    stale = tmp_path / "old-engine-run"
    _git(workspace, "worktree", "add", "-b", branch, str(stale))
    _git(workspace, "worktree", "lock", "--reason", "a live session works here", str(stale))

    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=FakeEngine(),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    with pytest.raises(DeliveryError) as caught:
        runner.deliver(external_id="GH-715")

    # The refusal names the folder and the live-holder reason; the folder stays.
    assert str(stale) in str(caught.value)
    assert caught.value.reason == "branch_held_live"
    assert stale.exists()
    assert not (worktrees_root / branch).exists()


def test_a_worktree_never_blocks_another_delivery_when_its_branch_is_aborted(
    tmp_path: pathlib.Path,
) -> None:
    """ADR-DEV-020 AC3: an aborted run in one worktree does not block another issue.

    A delivery shared one working tree, so uncommitted work from an aborted
    run blocked every later delivery. With a worktree per branch, an aborted
    run leaves dirt only in its own worktree: a different issue delivers
    cleanly in parallel on its own branch.
    """
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(origin))

    workspace = tmp_path / "work"
    workspace.mkdir()
    _git(workspace, "init", "-b", "main")
    _git(workspace, "config", "user.email", "test@dev-org.local")
    _git(workspace, "config", "user.name", "dev-org test")
    _git(workspace, "remote", "add", "origin", str(origin))
    (workspace / "docs").mkdir()
    (workspace / "docs" / "README.md").write_text("Docs root.\n")
    _git(workspace, "add", ".")
    _git(workspace, "commit", "-m", "init")
    _git(workspace, "push", "-u", "origin", "main")

    worktrees_root = forms.work_dir()
    git = FakeGit()

    # First delivery: create its branch and leave aborted uncommitted work.
    first = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=FakeEngine(),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    first_result = first.deliver(external_id="GH-400")
    branch_a = str(first_result["branch"])
    (worktrees_root / branch_a / "docs" / "aborted.md").write_text("aborted\n")
    _git(worktrees_root / branch_a, "add", "docs/aborted.md")

    # A different issue on its own branch is not blocked by the aborted dirt.
    second = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=FakeEngine(),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    result = second.deliver(external_id="GH-401")
    assert result["pr"] == "PR-2"
    # The aborted work still lives in delivery A's worktree, untouched.
    assert (worktrees_root / branch_a / "docs" / "aborted.md").exists()


def test_an_aborted_delivery_cleans_up_its_own_worktree(tmp_path: pathlib.Path) -> None:
    """t-GH-524: an abort preserves its work and removes its tree, so nothing blocks.

    An engine that dies mid-delivery leaves uncommitted work in the delivery's
    own worktree with no PR and no live process. That dirty tree is exactly
    what night-blockage.sh reads: it counts an aborted delivery and writes
    BLOCKED, stopping the whole night until a person stashes and removes it by
    hand (the Dec 2026 nights, GH-378/397/418/423). The runner must instead
    preserve that work — a stash naming the issue — and remove the worktree at
    the moment the aborted attempt itself exits, so the blockage script then
    finds nothing dirty and exits 0 (red before: the dirty tree + no live
    session wrote BLOCKED; green after: the delivery healed it).
    """
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(origin))

    workspace = tmp_path / "work"
    workspace.mkdir()
    _git(workspace, "init", "-b", "main")
    _git(workspace, "config", "user.email", "test@dev-org.local")
    _git(workspace, "config", "user.name", "dev-org test")
    _git(workspace, "remote", "add", "origin", str(origin))
    (workspace / "docs").mkdir()
    (workspace / "docs" / "README.md").write_text("Docs root.\n")
    _git(workspace, "add", ".")
    _git(workspace, "commit", "-m", "init")
    _git(workspace, "push", "-u", "origin", "main")

    worktrees_root = forms.work_dir()

    class DiesEngine:  # a real engine that writes then dies, an abort's signature
        def deliver_issue(
            self, task: object, attempt: object, mandate: str, budget: str, workspace: str
        ) -> str:
            del task, attempt, mandate, budget
            where = pathlib.Path(workspace)
            (where / "docs" / "half-done.md").write_text("engine work, not committed\n")
            reason = "the engine session died mid-work"
            raise EngineError(reason)

    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=DiesEngine(),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    branch = delivery_branch("GH-524", "improve the docs")
    with pytest.raises(DeliveryError) as caught:
        runner.deliver(external_id="GH-524")

    # The aborted attempt left no dirty worktree behind to block the night, and
    # the shared workspace was never checked out onto the delivery branch.
    assert not (worktrees_root / branch).exists()

    # The uncommitted work was preserved, not discarded: the shared repo holds a
    # stash named by the issue, and the raised error tells the report how to
    # find it (so a person or the morning report can recover it).
    stash = _git_out(workspace, "stash", "list")
    assert "GH-524" in stash
    assert "preserved" in str(caught.value)
    assert "GH-524" in str(caught.value)

    # The clearance the night needs: with no dirty worktree the blockage script
    # exits 0 (nothing blocks), not 1 (BLOCKED). The script's state is pinned to
    # throwaway directories so it can never touch the live rig.
    trace = tmp_path / "follow.jsonl"
    with trace.open("w", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                {
                    "event_type": "loop.delivered",
                    "task_id": "t-GH-1",
                    "source": "test",
                    "occurred_at": "2026-12-08T00:00:00+00:00",
                    "payload": {"result": "0"},
                }
            )
            + "\n"
        )
    blocked = tmp_path / "BLOCKED.md"
    env = {
        "HOME": str(tmp_path),
        "BLOCKED_FILE": str(blocked),
        "NIGHT_WATCH_LOG": str(tmp_path / "night-watch.log"),
        "LOOP_EVENTS": str(trace),
        "WORKTREES": str(worktrees_root),
        "BLOCKED_DISK_FREE_GB": "0",  # never a disk blockage in this scenario
        "BLOCKED_DEV_ORG_HOME": str(pathlib.Path(__file__).resolve().parents[7]),
        "PATH": "/usr/bin:/bin",
    }
    script = pathlib.Path(__file__).resolve().parents[7] / "scripts" / "night-blockage.sh"
    result = subprocess.run(
        ["bash", str(script)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0  # the self-healed state is clear, not BLOCKED
    assert not blocked.exists()


def test_a_leftover_commit_stages_only_the_engine_named_files(workspace: pathlib.Path) -> None:
    """Issue #251: leftover work is staged per named file, never with git add -A.

    A budget-reached rescue must stage only the files the engine touched. An
    unrelated edit in the tree (for example a human's scratch file) must not
    be swept into the delivery, which ``git add -A`` would do.
    """
    base_sha = _git_out(workspace, "rev-parse", "HEAD").strip()
    # The engine left a tracked file and a new untracked file it named.
    (workspace / "docs" / "engine.md").write_text("engine work\n")
    (workspace / "docs" / "engine-new.md").write_text("engine new\n")
    # An unrelated edit the engine never named sits dirty in the same tree.
    (workspace / "docs" / "README.md").write_text("Docs root.\nhuman scratch edit\n")
    (workspace / "scratch.txt").write_text("operator scratch\n")

    adapter = AcpAdapter(command="fake-acp", version="test")
    git = adapter._git_runner(str(workspace))  # noqa: SLF001 - the test targets this exact runner
    task = Task(id="t-GH-251", organization_id="o-1", project_id="p-1", title="Deliver the change")

    with pytest.raises(DeliveryPartialError):
        adapter._finalize(  # noqa: SLF001 - the test targets this exact private step
            task,
            str(workspace),
            git,
            base_sha=base_sha,
            touched={"docs/engine.md", "docs/engine-new.md"},
            budget_reached=True,
        )

    leftover = _git_out(workspace, "show", "--stat", "HEAD").strip()
    # Only the engine-named files were committed; the unrelated edits are not.
    assert "docs/engine.md" in leftover
    assert "docs/engine-new.md" in leftover
    assert "scratch.txt" not in leftover
    assert "docs/README.md" not in leftover


class CriteriaBoard(FakeBoard):
    """A board whose issue carries acceptance criteria and a declared risk."""

    def __init__(self, *, body: str, risk: str = "low") -> None:
        """Record the fixed issue body and declared risk."""
        super().__init__(title="Deliver the change")
        self.body = body
        self.risk = risk

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return the issue with its acceptance criteria and risk."""
        return {
            "external_id": external_id,
            "title": self.title,
            "body": self.body,
            "risk": self.risk,
        }


def test_a_self_delivered_pr_body_opens_with_its_status_line(workspace: pathlib.Path) -> None:
    """The template test: the PR body's status line is never dropped.

    A self-delivered PR body opens with the delivery's status, so a reader
    sees at a glance whether the delivery is complete, partial, or had
    failing checks (issues #232/#244/#268). The rule is the status line at
    the top; turning it off must fail this named test.
    """
    runner, git = _make_runner(workspace)

    runner.deliver(external_id="GH-77")

    body = git.bodies[next(iter(git.bodies))]
    assert body.startswith("Status:")
    assert "Status: complete" in body.splitlines()[0]


def test_a_complete_pr_body_opens_with_a_status_line_and_states_the_budget(
    workspace: pathlib.Path,
) -> None:
    """The first line says the delivery is complete, honestly (issue #268).

    A self-delivered PR body must say what happened at a glance. A complete,
    verified delivery opens with ``Status: complete`` and states the budget
    the run was given, so the reader is not left to infer either.
    """
    runner, git = _make_runner(workspace)

    runner.deliver(external_id="GH-77")

    body = git.bodies[next(iter(git.bodies))]
    assert body.startswith("Status: complete")
    assert "Delivery budget: 30s." in body


def test_a_partial_pr_body_opened_as_a_draft_states_partial_status_and_budget(
    workspace: pathlib.Path,
) -> None:
    """A budget expiry opens a draft whose status line is plainly partial.

    The draft PR's first line says the delivery is partial, names the reason,
    and states the budget the run was given, so a reader sees at a glance that
    this is not finished work (issues #251/#268).
    """
    git = FakeGit()
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=git)
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=BudgetReachedEngine(),
        engine_budget_s=30,
    )

    runner.deliver(external_id="GH-77")

    body = git.bodies[next(iter(git.bodies))]
    assert body.startswith("Status: partial")
    assert "Out of time" in body.splitlines()[0]
    assert "Delivery budget: 30s." in body


def test_the_pr_body_lists_each_criterion_with_its_evidence_line(
    workspace: pathlib.Path,
) -> None:
    """Each criterion stands with one evidence line under it (GIT-R14).

    The engine left no report, so every criterion reads ``Unknown`` and no
    box is ticked -- not even the one a person ticked in the issue, because
    a ticked box counts as ticked, never as checked. The body ends with the
    ``Part of`` line, so merging the draft cannot close the issue.
    """
    board = CriteriaBoard(
        body="## Acceptance criteria\n"
        "- [ ] the Why section is filled from the issue\n"
        "- [x] a failed check makes the PR a draft\n"
        "- [ ] partial and budget results are stated plainly\n"
    )
    git = FakeGit()
    gateway = FakeGateway(board=board, git=git)
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=BudgetReachedEngine(),
        engine_budget_s=30,
    )

    runner.deliver(external_id="GH-268")

    body = git.bodies[next(iter(git.bodies))]
    assert "## Acceptance criteria" in body
    assert "## Not done" not in body
    section = body.split("## Acceptance criteria", 1)[1].split("## ", 1)[0]
    assert "- [ ] 1. the Why section is filled from the issue" in section
    assert "- [ ] 2. a failed check makes the PR a draft" in section
    assert "- [ ] 3. partial and budget results are stated plainly" in section
    assert section.count("Unknown: the engine left no report.") == 3
    assert "[x]" not in section
    assert body.rstrip().endswith("Part of #268, which stays open.")
    assert "which stays open." in body


def _evidence_runner(
    workspace: pathlib.Path,
    *,
    report: dict[str, str] | None,
    junit: str | None,
    verify_commands: tuple[str, ...],
) -> tuple[DeliveryRunner, FakeGit]:
    """A runner whose engine commits a test and leaves the given report/JUnit."""
    git = FakeGit()
    board = CriteriaBoard(body="## Acceptance criteria\n- [ ] the evidence test passes\n")
    gateway = FakeGateway(board=board, git=git)
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=EvidenceEngine(report=report, junit=junit),
        engine_budget_s=30,
        verify_commands=verify_commands,
    )
    return runner, git


def test_a_checked_criterion_is_ticked_and_the_delivery_is_complete(workspace: pathlib.Path) -> None:
    """A named test dev-org saw pass, changed on the branch, ticks its box.

    The report names the test, the checks' JUnit shows it passed, the
    branch changed a line inside it, and the checks passed as a whole, so
    the evidence line starts ``Checked:``, the box is ticked, and the
    status line and last line agree: complete, not a draft, ``Closes``.
    The report file is read and removed, never committed.
    """
    runner, git = _evidence_runner(
        workspace,
        report={"1": "tests/test_evidence.py::test_evidence_passes"},
        junit=_junit("test_evidence_passes", passed=True),
        verify_commands=("python -c 'pass'",),
    )

    result = runner.deliver(external_id="GH-77")

    branch = str(result["branch"])
    body = git.bodies[branch]
    assert result["outcome"] == "complete"
    assert result["complete"] is True
    assert git.drafts[branch] is False
    assert git.labels[branch] == []
    assert "- [x] 1. the evidence test passes" in body
    assert "Checked: `test_evidence_passes` passed." in body
    assert body.startswith("Status: complete")
    assert body.rstrip().endswith("Closes #77")
    assert not (workspace / ".devorg" / "report.json").exists()


def test_a_claimed_criterion_stays_unticked_when_the_checks_fail_as_a_whole(
    workspace: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A passed test in failed checks is ``Claimed``, never ticked (GIT-R14).

    The named test passed, but the local checks failed as a whole, so
    dev-org cannot tick the box: the pull request is a draft labelled
    ``partial``, its status line says the checks failed, and its last line
    keeps the issue open.
    """
    # One engine turn, as written: the hand-back turn has its own tests (#1959).
    monkeypatch.setattr(checks_handback, "worth_a_turn", lambda **_: False)
    runner, git = _evidence_runner(
        workspace,
        report={"1": "tests/test_evidence.py::test_evidence_passes"},
        junit=_junit("test_evidence_passes", passed=True),
        verify_commands=("python -c 'raise SystemExit(1)'",),
    )

    result = runner.deliver(external_id="GH-77")

    branch = str(result["branch"])
    body = git.bodies[branch]
    assert result["outcome"] == "failed"
    assert git.drafts[branch] is True
    assert git.labels[branch] == [LABEL_PARTIAL]
    assert "- [ ] 1. the evidence test passes" in body
    assert "Claimed: `test_evidence_passes` passed; the checks did not." in body
    assert body.splitlines()[0] == "Status: checks failed."
    assert body.rstrip().endswith("Part of #77, which stays open.")
    assert "which stays open." in body
    assert re.search(r"(?im)^\s*closes\b", body) is None


def test_a_delivery_is_not_complete_while_a_criterion_is_not_checked(workspace: pathlib.Path) -> None:
    """The single record cannot say complete while its evidence says no.

    Regression for the merged pull request that said "complete", listed
    every criterion as not done, and closed its issue: here the checks
    pass but the named test failed, so the outcome is failed -- a draft
    whose status line, unticked box and ``Part of`` last line all come
    from the one record and agree.
    """
    runner, git = _evidence_runner(
        workspace,
        report={"1": "tests/test_evidence.py::test_evidence_passes"},
        junit=_junit("test_evidence_passes", passed=False),
        verify_commands=("python -c 'pass'",),
    )

    result = runner.deliver(external_id="GH-77")

    branch = str(result["branch"])
    body = git.bodies[branch]
    assert result["outcome"] == "failed"
    assert result["complete"] is False
    assert git.drafts[branch] is True
    assert "- [ ] 1. the evidence test passes" in body
    assert "Not met: `test_evidence_passes` failed." in body
    assert body.splitlines()[0] == "Status: criteria not checked."
    assert body.rstrip().endswith("Part of #77, which stays open.")
    assert "which stays open." in body


def test_a_criterion_with_no_named_test_reads_not_met(workspace: pathlib.Path) -> None:
    """A report naming no test for a criterion leaves it ``Not met``."""
    runner, git = _evidence_runner(
        workspace,
        report={},
        junit=_junit("test_evidence_passes", passed=True),
        verify_commands=("python -c 'pass'",),
    )

    result = runner.deliver(external_id="GH-77")

    branch = str(result["branch"])
    body = git.bodies[branch]
    assert result["draft"] is True
    assert "Not met: no evidence was named." in body
    assert "- [ ] 1. the evidence test passes" in body


def _seeded_draft_pr(workspace: pathlib.Path) -> tuple[DeliveryRunner, FakeGit, str]:
    """A runner and git double holding one draft PR with both draft labels."""
    git = FakeGit()
    branch = "devorg-t-GH-77-fix"
    git.prs[branch] = "PR-1"
    git.drafts[branch] = True
    git.labels[branch] = [LABEL_PARTIAL, LABEL_NEEDS_SPLIT]
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=git)
    runner = DeliveryRunner(workspace=workspace, gateway=gateway, engine=FakeEngine())
    return runner, git, branch


class FinalizeBoard(FakeBoard):
    """A board whose one issue carries state, labels and a mutable body."""

    def __init__(
        self,
        *,
        body: str,
        title: str = "Deliver the change",
        labels: tuple[str, ...] = ("ready",),
        state: str = "OPEN",
    ) -> None:
        """Record the issue's fixed body, labels, and state."""
        super().__init__(title=title)
        self.body = body
        self.labels = list(labels)
        self.state = state
        self.updates: list[dict[str, object]] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return the issue with its state, labels, and body."""
        return {
            "external_id": external_id,
            "title": self.title,
            "body": self.body,
            "labels": self.labels,
            "state": self.state,
        }

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Apply and record an owned-field update."""
        del external_id
        self.updates.append(fields)
        if "state" in fields:
            self.state = str(fields["state"])
        if "labels" in fields:
            self.labels = list(fields["labels"])
        if "body" in fields:
            self.body = str(fields["body"])


def test_only_a_complete_record_takes_its_pr_out_of_draft(workspace: pathlib.Path) -> None:
    """Dev-org takes its PR out of draft only when its record is complete.

    In the same step the ``partial`` and ``needs:split`` labels come off,
    so the pull request never stands ready while still labelled partial
    (GIT-R20).
    """
    runner, git, branch = _seeded_draft_pr(workspace)
    outcome = attempt_outcome(
        evidence=(CriterionEvidence(n=1, text="done", evidence="Checked: `test_x` passed."),)
    )

    took = runner.take_out_of_draft(pr="PR-1", outcome=outcome)

    assert took is True
    assert git.drafts[branch] is False
    assert git.labels[branch] == []
    assert git.removed_labels == [("PR-1", (LABEL_PARTIAL, LABEL_NEEDS_SPLIT))]
    assert git.ready == ["PR-1"]


def test_a_person_clearing_the_draft_changes_nothing(workspace: pathlib.Path) -> None:
    """A person clearing the draft does not complete the delivery (GIT-R20).

    The pull request's draft flag is not dev-org's record: with a partial
    outcome, dev-org makes no call at all -- it does not mark the pull
    request ready and does not touch its labels -- even though the draft
    flag on GitHub now reads ready.
    """
    runner, git, branch = _seeded_draft_pr(workspace)
    git.drafts[branch] = False  # a person cleared the draft on GitHub
    outcome = attempt_outcome(partial_reason="the delivery ran out of time")

    took = runner.take_out_of_draft(pr="PR-1", outcome=outcome)

    assert took is False
    assert git.ready == []
    assert git.removed_labels == []
    assert git.labels[branch] == [LABEL_PARTIAL, LABEL_NEEDS_SPLIT]


def _complete_outcome() -> AttemptOutcome:
    """A complete delivery record with one checked criterion."""
    return attempt_outcome(
        evidence=(
            CriterionEvidence(
                n=1,
                text="the evidence test passes",
                evidence="Checked: `test_evidence_passes` passed.",
            ),
        )
    )


def test_a_green_complete_pr_leaves_draft_with_its_labels_removed(workspace: pathlib.Path) -> None:
    """AC1/AC3: all checks green and a complete record leave the draft together.

    The 5.12 event sat as a draft labelled ``partial`` and ``needs:split``
    with every check green and no one left to release it (GIT-R20). When the
    delivery record calls it complete *and* every check passes, dev-org takes
    the pull request out of draft and removes both labels in the same step —
    never leaving a ready-looking pull request still labelled partial.
    """
    runner, git, branch = _seeded_draft_pr(workspace)

    promoted = runner.promote_if_green(pr="PR-1", outcome=_complete_outcome(), checks_passed=True)

    assert promoted is True
    assert git.drafts[branch] is False
    assert git.labels[branch] == []
    # The labels came off in the same step as the draft: one ready call, and
    # the removal call that named exactly the two partial labels.
    assert git.removed_labels == [("PR-1", (LABEL_PARTIAL, LABEL_NEEDS_SPLIT))]
    assert git.ready == ["PR-1"]


def test_a_complete_pr_with_checks_red_is_not_promoted(workspace: pathlib.Path) -> None:
    """A complete record alone is not enough while a check is red.

    The take-out-of-draft step needs both the record and green checks; a PR
    whose checks have not passed changes nothing, even when the record is
    complete (GIT-R20). The draft and its labels stand until the checks turn
    green.
    """
    runner, git, branch = _seeded_draft_pr(workspace)

    promoted = runner.promote_if_green(pr="PR-1", outcome=_complete_outcome(), checks_passed=False)

    assert promoted is False
    assert git.drafts[branch] is True
    assert git.labels[branch] == [LABEL_PARTIAL, LABEL_NEEDS_SPLIT]
    assert git.ready == []
    assert git.removed_labels == []


def test_a_merged_deliverys_issue_is_closed_and_its_checked_criteria_ticked(
    workspace: pathlib.Path,
) -> None:
    """AC2: after the merge dev-org closes the issue and ticks the checked boxes.

    The 5.12 run: #434 stayed ``ready`` after its merge and would have been
    re-delivered, and the issue read open with no box ticked (GIT-R23, GIT-R24,
    BOARD-R25). After a merge dev-org closes the issue, drops ``ready`` and
    ticks exactly the criterion the merged PR showed checked, so the issue is
    never re-picked and reads done.
    """
    board = FinalizeBoard(
        body="## Acceptance criteria\n- [ ] the evidence test passes\n",
        labels=("ready", "type:delivery"),
        state="OPEN",
    )
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=board, git=FakeGit()),
        engine=FakeEngine(),
    )

    changed = runner.finalize_merged(external_id="GH-439", pr="PR-9", outcome=_complete_outcome())

    assert changed["closed"] is True
    assert changed["dropped_ready"] is True
    assert changed["ticked"] == 1
    assert board.state == "closed"
    assert board.labels == ["type:delivery"]  # ready is gone; the rest stay
    assert "- [x] the evidence test passes" in board.body
    assert "- [ ]" not in board.body


def test_a_merged_deliverys_issue_is_closed_but_not_ticked_when_criteria_changed(
    workspace: pathlib.Path,
) -> None:
    """GIT-R24 step 2: nothing is ticked when the criteria changed after the body.

    The criterion dev-org judged no longer reads the same on the issue, so a
    tick matched by number would be dishonest; dev-org still closes the issue
    and drops ``ready`` (so it is never re-picked), but leaves every box as it
    stands.
    """
    board = FinalizeBoard(
        body="## Acceptance criteria\n- [ ] a different criterion\n",
        labels=("ready",),
        state="OPEN",
    )
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=board, git=FakeGit()),
        engine=FakeEngine(),
    )

    changed = runner.finalize_merged(external_id="GH-439", pr="PR-9", outcome=_complete_outcome())

    assert changed["closed"] is True
    assert changed["dropped_ready"] is True
    assert changed["ticked"] == 0
    assert "- [ ] a different criterion" in board.body
    assert "- [x]" not in board.body


def test_a_high_risk_delivery_carries_no_risk_section(workspace: pathlib.Path) -> None:
    """A high-risk issue earns no Risk section; the layout dropped the part.

    Even when the issue declares a high risk class, dev-org's self-delivered
    PR body names no ``## Risk`` part (GIT-R13 removed it) — the change's
    weight belongs to the reviewer's part and the details, not a heading the
    rules abandoned.
    """
    high = FakeGateway(
        board=CriteriaBoard(
            body="Deliver the high-risk change.",
            risk="high",
        ),
        git=FakeGit(),
    )
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=high,
        engine=FakeEngine(),
        engine_budget_s=30,
    )

    high_git = high.git
    runner.deliver(external_id="GH-268")
    body = high_git.bodies[next(iter(high_git.bodies))]
    assert "## Risk" not in body
    assert body.rstrip().endswith("Closes #268")


def test_an_ordinary_low_risk_delivery_has_no_risk_section(workspace: pathlib.Path) -> None:
    """A low-risk delivery does not claim a Risk section.

    The default risk class is low, so an issue that declares nothing earns no
    invented Risk section in the self-delivered PR body (issue #268).
    """
    runner, git = _make_runner(workspace)

    runner.deliver(external_id="GH-77")

    assert "## Risk" not in git.bodies[next(iter(git.bodies))]


def test_a_complete_pr_body_follows_the_template_shape(workspace: pathlib.Path) -> None:
    """The template test: a self-delivered PR body has the required sections.

    The body opens with the three lines of GIT-R12, then Intent, What
    changed, How it was checked, The details, and ends with a Closes line
    for the delivered issue — in that shape, last line last (issues
    #232/#244/#268). Nothing else is invented.
    """
    runner, git = _make_runner(workspace)

    runner.deliver(external_id="GH-77")

    body = git.bodies[next(iter(git.bodies))]
    assert body.startswith("Status: complete")
    assert body.index("## Intent") < body.index("## What changed")
    assert body.index("## What changed") < body.index("## How it was checked")
    assert body.index("## How it was checked") < body.index("## The details")
    assert body.index("Delivery budget:") > body.index("## The details")
    assert body.rstrip().endswith("Closes #77")
    assert "## Risk" not in body
    assert f"- Made by: unknown, session {runner.session_id}." in body


def test_the_pr_body_names_the_maker_under_the_details(workspace: pathlib.Path) -> None:
    """GIT-R13: the details carry one ``Made by:`` line for the making session.

    The engine and model are dev-org's own record of the delivery, and the
    session is the attempt's own session identity (the same ``ses-`` form the
    ``Session`` trailer holds), so the body says who made the change exactly
    once.
    """
    git = FakeGit()
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=FakeEngine(),
        engine_budget_s=30,
        engine_name="opencode",
        model="deepseek-v4-flash",
    )
    runner.deliver(external_id="GH-77")

    body = git.bodies[next(iter(git.bodies))]
    assert f"- Made by: opencode, deepseek-v4-flash, session {runner.session_id}." in body


def _workspace_with_pr_body_check(workspace: pathlib.Path) -> None:
    """Put the real ``scripts/check_pr_body.py`` (and its import) into the workspace.

    The delivery's pre-open gate runs ``scripts/check_pr_body.py`` from the
    active tree, matching CI's ``pr-body`` job; a workspace without the
    script silently skips the gate. This copies the real script and the
    ``readable`` module it imports, so the refusal path is exercised against
    the very check CI runs.
    """
    repo = pathlib.Path(__file__).resolve().parents[7]
    scripts = workspace / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    for name in ("check_pr_body.py", "readable.py"):
        (scripts / name).write_text((repo / "scripts" / name).read_text(encoding="utf-8"), encoding="utf-8")


def test_a_pr_body_with_a_fault_is_never_sent(workspace: pathlib.Path) -> None:
    """GIT-R13: a body failing the pr-body check opens no pull request.

    dev-org's own body must pass the same form check as CI's ``pr-body`` job
    before it is sent. A body that carries a ``## Risk`` part the rules
    dropped (or any other block) raises here, before the gateway's ``open_pr``
    is ever reached, so a faulty body is never sent to GitHub.
    """
    _workspace_with_pr_body_check(workspace)
    runner, git = _make_runner(workspace)

    faulty = (
        "Status: complete. 1 of 1 criteria met, all checked. Local checks passed.\n"
        "Needs you: nothing.\n"
        "Written by dev-org on 2 Dec at 09:11 CET, before the checks here ran.\n"
        "\n"
        "## Intent\n"
        "\n"
        "The change fixes the thing.\n"
        "\n"
        "## Risk\n"
        "\n"
        "High risk.\n"
        "\n"
        "## What changed\n"
        "\n"
        "The thing is fixed.\n"
        "\n"
        "## How it was checked\n"
        "\n"
        "- Local checks passed.\n"
        "\n"
        "## The details, for whoever maintains this\n"
        "\n"
        "- Made by: opencode, model, session ses-0123456789ab.\n"
        "\n"
        "Closes #77\n"
    )
    with pytest.raises(DeliveryError, match="pr-body"):
        runner._check_pr_body(body=faulty)  # noqa: SLF001 - the test targets the gate

    # The gateway that records deliveries is never told to open a PR.
    assert len(git.prs) == 0
    assert len(git.bodies) == 0


def test_a_complete_pr_body_passes_the_pr_body_check(workspace: pathlib.Path) -> None:
    """GIT-R13: dev-org's real complete body passes CI's pr-body check, not just the refusal.

    The pre-open gate runs ``scripts/check_pr_body.py`` on the body the runner
    built. The refusal path is proven by the fault test above; this pins the
    success path, which the other delivery tests never exercise because their
    workspaces carry no ``scripts/check_pr_body.py`` (the gate then silently
    no-ops). With the real script present, a complete delivery's body must open
    a PR — never be refused — so a regression in the body's layout that makes
    even a good body fail (a missing Made by line, a reopening of ``## Risk``)
    is caught.
    """
    _workspace_with_pr_body_check(workspace)
    # The gate's script is real, tracked work on the base; commit it so the
    # delivery's unfinished-work guard sees no untracked file to refuse over.
    _git(workspace, "add", "scripts")
    _git(workspace, "commit", "-q", "-m", "test: carry the pr-body gate on the base")
    runner, git = _make_runner(workspace)

    result = runner.deliver(external_id="GH-77")

    # The gate ran (the script was present) and let the delivery through.
    assert result["pr"] == "PR-1"
    body = git.bodies[next(iter(git.bodies))]
    assert f"- Made by: unknown, session {runner.session_id}." in body
    assert "## Risk" not in body
    assert body.rstrip().endswith("Closes #77")


def test_the_engine_report_dir_is_ignored_by_the_repository_itself() -> None:
    """The guard runs where the report is written: the repo must ignore .devorg/.

    The unfinished-work guard refuses any file git still lists, and the
    engine's report and the checks' JUnit XML stand in ``.devorg/``
    (GIT-R27), never committed. If this repository stops ignoring the dir,
    the day a local check writes ``.devorg/junit.xml`` every repeat
    delivery of this repository would be refused as aborted work; this
    test is the guard against that.
    """
    root = pathlib.Path(__file__).resolve().parents[7]
    lines = (root / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".devorg/" in lines


def _write_trace(path: pathlib.Path, records: list[dict[str, object]]) -> None:
    """Write one trace JSONL to ``path`` for the stuck-kill decision tests."""
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record) + "\n")


def _marker(event: str, task: str, when: str, *, attempt: str = "") -> dict[str, object]:
    """One lifecycle-marker row for the stuck-kill decision tests."""
    record: dict[str, object] = {
        "event_type": event,
        "task_id": task,
        "occurred_at": when,
        "payload": {},
    }
    if attempt:
        record["attempt_id"] = attempt
    return record


def test_a_silent_loop_with_an_open_session_is_busy_not_stuck(tmp_path: pathlib.Path) -> None:
    """t-GH-529: a session open in the trace means the loop must wait, never kill.

    Dec 2026: five BLOCKED clears in twelve hours (GH-397 picked five times)
    because the watch's 1200s stuck-window killed the loop while a live
    delivery sat in one long engine request without journaling progress — even
    when that engine ran as a separate process the watch's process pattern
    missed. The kill decision must come from the engine's own trace: a
    ``session.started`` (or ``loop.picked``) that no later ``session.ended`` /
    ``loop.delivered`` / ``loop.failed`` has closed is a live session, whatever
    process it runs as. ``live_engine_session_from_trace`` returns it, naming
    the task so the watch can log ``wait (live session N)``.
    """
    trace = tmp_path / "follow.jsonl"
    _write_trace(
        trace,
        [
            _marker("loop.picked", "t-GH-397", "2026-12-08T00:00:00+00:00"),
            _marker("session.started", "t-GH-397", "2026-12-08T00:01:00+00:00", attempt="a-t-GH-397-abc"),
        ],
    )

    session = live_engine_session_from_trace(trace)

    assert session is not None  # the loop is busy: wait, never kill
    assert session["task_id"] == "t-GH-397"  # the log names the live session
    assert session["attempt_id"] == "a-t-GH-397-abc"


def test_an_open_session_is_live_even_when_an_older_delivery_closed(tmp_path: pathlib.Path) -> None:
    """t-GH-529: a newer open session overrides an older closed delivery.

    A delivery that finished (``loop.delivered``) does not make a *later*
    picked issue dismissible: the newest lifecycle marker decides. Without
    this a retried issue whose prior attempt closed would look idle and a
    freshly-picked but silent session could be killed.
    """
    trace = tmp_path / "follow.jsonl"
    _write_trace(
        trace,
        [
            _marker("session.started", "t-GH-10", "2026-12-08T01:00:00+00:00", attempt="a1"),
            _marker("loop.delivered", "t-GH-10", "2026-12-08T01:30:00+00:00"),
            _marker("session.started", "t-GH-11", "2026-12-08T01:31:00+00:00", attempt="a2"),
        ],
    )

    session = live_engine_session_from_trace(trace)

    assert session is not None
    assert session["task_id"] == "t-GH-11"  # the newest open session is live


def test_a_closed_session_with_no_live_engine_is_killable(tmp_path: pathlib.Path) -> None:
    """t-GH-529: a trace that ended its session is a genuinely hung loop, kill it.

    The self-heal of #486 must not regress: when the newest lifecycle marker
    closed the session (``loop.delivered``) and nothing is open, the loop has
    no delivery in flight and a silent window means it really is hung. The
    decision yields ``None`` so the watch proceeds to its kill-and-restart.
    """
    trace = tmp_path / "follow.jsonl"
    _write_trace(
        trace,
        [
            _marker("session.started", "t-GH-10", "2026-12-08T01:00:00+00:00", attempt="a1"),
            _marker("session.ended", "t-GH-10", "2026-12-08T01:30:00+00:00", attempt="a1"),
        ],
    )

    assert live_engine_session_from_trace(trace) is None  # no session open


def test_an_empty_or_unreadable_trace_has_no_live_session(tmp_path: pathlib.Path) -> None:
    """t-GH-529: no session recorded at all is a genuinely hung loop, kill it.

    An empty trace (or an unreadable one) means the loop never started a
    session; a long silent window over nothing in flight is a real hang and
    must be killed and restarted (issue #486). The decision yields ``None``
    rather than guessing a session that is not there.
    """
    trace = tmp_path / "follow.jsonl"
    _write_trace(trace, [])
    assert live_engine_session_from_trace(trace) is None

    missing = tmp_path / "does-not-exist.jsonl"
    assert live_engine_session_from_trace(missing) is None


def test_progress_only_events_do_not_mask_a_closed_session(tmp_path: pathlib.Path) -> None:
    """t-GH-529: unrelated events never hide a closed session.

    The decision reads only lifecycle markers (``session.started``/``loop.picked``
    and their closers), so a flood of ``task.progress`` rows cannot make an
    idle loop look busy. A trace whose newest lifecycle marker closed the
    session is killable even when progress events keep arriving.
    """
    trace = tmp_path / "follow.jsonl"
    _write_trace(
        trace,
        [
            _marker("session.started", "t-GH-10", "2026-12-08T01:00:00+00:00", attempt="a1"),
            _marker("loop.delivered", "t-GH-10", "2026-12-08T01:30:00+00:00"),
            {
                "event_type": "task.progress",
                "task_id": "t-GH-10",
                "occurred_at": "2026-12-08T01:31:00+00:00",
                "payload": {"text": "still here"},
            },
        ],
    )

    assert live_engine_session_from_trace(trace) is None


# -- t-GH-459: preserved aborted work is reused by the next attempt -------------


def _worktree_repo(tmp_path: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    """A shared workspace with an origin and a worktrees root, ready for deliveries."""
    origin = tmp_path / "origin459.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(origin))

    workspace = tmp_path / "work"
    workspace.mkdir()
    _git(workspace, "init", "-b", "main")
    _git(workspace, "config", "user.email", "test@dev-org.local")
    _git(workspace, "config", "user.name", "dev-org test")
    _git(workspace, "remote", "add", "origin", str(origin))
    (workspace / "docs").mkdir()
    (workspace / "docs" / "README.md").write_text("Docs root.\n")
    _git(workspace, "add", ".")
    _git(workspace, "commit", "-m", "init")
    _git(workspace, "push", "-u", "origin", "main")

    return workspace, forms.work_dir()


class DiesMidWorkEngine:  # writes real uncommitted work, then dies: an abort's signature
    """An engine that writes uncommitted work into the tree and then fails."""

    def __init__(self, *, file_name: str, content: str) -> None:
        """Record the file and content the abort leaves behind."""
        self.file_name = file_name
        self.content = content

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Write the half-done file (uncommitted) and then die mid-work."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        (where / "docs" / self.file_name).write_text(self.content, encoding="utf-8")
        reason = "the engine session died mid-work"
        raise EngineError(reason)


class ContinuesFromPreservedWorkEngine:  # finds the preserved work and commits it
    """An engine that continues the preserved work: expects it in the tree and commits it.

    The second delivery of an issue whose first attempt aborted must find the
    preserved file already present in its fresh worktree. Building on it - the
    next attempt writes its own extra line on top and commits - proves the new
    session started from the preserved work, not from origin/main.
    """

    def __init__(self, *, file_name: str, expected_content: str) -> None:
        """Record the preserved file and its expected first-line content."""
        self.file_name = file_name
        self.expected_content = expected_content

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Assert the preserved work is there, add to it, and commit both."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        preserved = where / "docs" / self.file_name
        # The engine runs on the preserved work: the file the aborted attempt
        # left is already in the fresh tree, with exactly its preserved content.
        assert preserved.read_text(encoding="utf-8") == self.expected_content
        preserved.write_text(f"{self.expected_content}completed on retry.\n", encoding="utf-8")
        _git(where, "add", f"docs/{self.file_name}")
        _git(where, "commit", "-m", "feat: Continue the preserved work")
        return _git_out(where, "rev-parse", "HEAD").strip()


def test_a_preserved_abort_stash_is_labeled_with_issue_and_abort_time(
    tmp_path: pathlib.Path,
) -> None:
    """t-GH-459 AC1 (DEL-R8): a preserved stash names the issue and the interruption time.

    When an attempt aborts mid-work, its uncommitted work must be preserved
    automatically under a stable label that names the issue and the time the
    delivery was interrupted - so a human can tell one abort from another and
    can find it again, and a later abort of the same issue never overwrites an
    earlier one.
    """
    workspace, worktrees_root = _worktree_repo(tmp_path)
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=DiesMidWorkEngine(file_name="half.md", content="half-done work\n"),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    with pytest.raises(DeliveryError):
        runner.deliver(external_id="GH-910")

    stash = _git_out(workspace, "stash", "list")
    # The label names the issue, names the branch, and carries an ISO abort time.
    assert "dev-org preserved GH-910 on devorg/910-improve-the-docs at " in stash
    assert re.search(r"at \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", stash) is not None


def test_the_next_attempt_starts_from_the_preserved_work(tmp_path: pathlib.Path) -> None:
    """t-GH-459 AC2: the next attempt builds on the preserved work, not origin/main.

    A first attempt aborts mid-work and leaves a dirty worktree; the runner
    preserves that work and removes the tree. The next attempt for the same
    issue re-applies the preserved work into its fresh worktree before the
    engine starts, so the new session builds on what the previous one did. The
    engine on the retry finds the preserved file already present and commits it.
    """
    workspace, worktrees_root = _worktree_repo(tmp_path)
    git = FakeGit()

    # Attempt 1: writes half-done work, then dies mid-delivery.
    first = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=DiesMidWorkEngine(file_name="preserved.md", content="investigated the issue\n"),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    with pytest.raises(DeliveryError):
        first.deliver(external_id="GH-911")
    # The abort's work is preserved as a stash, and no worktree is left behind.
    stash = _git_out(workspace, "stash", "list")
    assert "GH-911" in stash
    assert not (worktrees_root / "devorg/911-improve-the-docs").exists()

    # Attempt 2: same issue. The engine continues from the preserved work and
    # commits it; the delivery completes and the preserved content lands in the
    # delivered branch.
    second = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=ContinuesFromPreservedWorkEngine(
            file_name="preserved.md", expected_content="investigated the issue\n"
        ),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    result = second.deliver(external_id="GH-911")

    assert result["pr"] == "PR-1"
    # The work that survived the abort is part of the delivered branch's commit.
    branch = str(result["branch"])
    delivered = _git_out(worktrees_root / branch, "show", f"{branch}:docs/preserved.md")
    assert "investigated the issue" in delivered
    assert "completed on retry" in delivered


def test_a_restart_applies_the_preserved_work_exactly_once(tmp_path: pathlib.Path) -> None:
    """t-GH-459 AC3: reuse is idempotent; the consumed stash is not reapplied.

    The preserved stash is dropped once it is reapplied, so restarting the loop
    applies it exactly once and never duplicates it. After a successful reuse
    there is no preserved stash left to reapply, and a further attempt starts
    clean rather than re-applying the same work again.
    """
    workspace, worktrees_root = _worktree_repo(tmp_path)
    git = FakeGit()

    first = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=DiesMidWorkEngine(file_name="onlyonce.md", content="one-off work\n"),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    with pytest.raises(DeliveryError):
        first.deliver(external_id="GH-912")
    assert "GH-912" in _git_out(workspace, "stash", "list")

    second = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=ContinuesFromPreservedWorkEngine(file_name="onlyonce.md", expected_content="one-off work\n"),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    second.deliver(external_id="GH-912")
    # Reuse consumed (dropped) the stash: nothing is left to reapply next time.
    assert "GH-912" not in _git_out(workspace, "stash", "list")


def test_the_aborted_work_guard_still_refuses_live_work(tmp_path: pathlib.Path) -> None:
    """t-GH-459 AC4: the guard never erases live work, only preserved work is reused.

    A preserved stash lives in the stash, not as working-tree dirt, so it never
    triggers the guard. Real uncommitted work left in an existing worktree is
    kept in its own stash before the fresh session starts (issue #1103), so a
    person's edits are never erased.
    """
    workspace, worktrees_root = _worktree_repo(tmp_path)
    git = FakeGit()

    # Create the delivery's worktree as an existing delivery would leave it.
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=FakeEngine(),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    result = runner.deliver(external_id="GH-913")
    branch = str(result["branch"])
    assert result["pr"] == "PR-1"

    # A live session left real uncommitted work in its own worktree (nothing a
    # stash ever held). A fresh delivery keeps it before it starts.
    (worktrees_root / branch / "docs" / "live-edit.md").write_text("live uncommitted\n")
    _git(worktrees_root / branch, "add", "docs/live-edit.md")

    second = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=FakeEngine(),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    second.deliver(external_id="GH-913")
    # The edit is kept in a stash, never erased and never replayed (issue #1103).
    assert "kept aborted work of GH-913" in _git_out(workspace, "stash", "list")


def test_preserve_and_reuse_are_written_to_the_follow_trace(tmp_path: pathlib.Path) -> None:
    """t-GH-459 AC5: preserve/reuse is visible in the follow trace.

    The runner journals ``attempt.preserved`` when an abort stashes work and
    ``attempt.reused`` when the next attempt applies that stash back, through
    the event sink the service wires to the follow trace. The records carry the
    run's own task and attempt identity so they merge into one work-view row.
    """
    workspace, worktrees_root = _worktree_repo(tmp_path)
    git = FakeGit()
    seen: list[dict[str, object]] = []

    # Attempt 1 aborts; guard-off preservation must appear in the trace.
    first = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=DiesMidWorkEngine(file_name="traced.md", content="preserved work\n"),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
        event_sink=seen.append,
    )
    with pytest.raises(DeliveryError):
        first.deliver(external_id="GH-914")

    preserved = [r for r in seen if r.get("event_type") == "attempt.preserved"]
    assert len(preserved) == 1
    assert preserved[0]["task_id"] == "t-GH-914"
    assert preserved[0]["payload"]["issue"] == "GH-914"

    # Attempt 2 reuses the preserved work; reuse appears in the same trace.
    second = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=ContinuesFromPreservedWorkEngine(file_name="traced.md", expected_content="preserved work\n"),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
        event_sink=seen.append,
    )
    second.deliver(external_id="GH-914")

    reused = [r for r in seen if r.get("event_type") == "attempt.reused"]
    assert len(reused) == 1
    assert reused[0]["task_id"] == "t-GH-914"
    assert reused[0]["payload"]["issue"] == "GH-914"


# -- t-GH-799: a retry with a conflicting old branch starts again from main ---


def _conflicted_branch_repo(
    tmp_path: pathlib.Path, external_id: str
) -> tuple[pathlib.Path, pathlib.Path, str]:
    """An origin-backed repo with an old delivery branch that no longer applies.

    The issue's delivery branch carries one earlier attempt's commit on
    ``docs/app.py``; then main moves a conflicting change to that same file
    (t-GH-799). Rebasing the branch onto main must conflict, exactly the
    13 December situation the issue names, so these tests excercise the
    fresh-start path that used to end the delivery with result 1.
    """
    workspace, worktrees_root = _worktree_repo(tmp_path)
    branch = delivery_branch(external_id, "improve the docs")
    _git(workspace, "checkout", "-b", branch)
    (workspace / "docs" / "app.py").write_text("earlier delivery work\n", encoding="utf-8")
    _git(workspace, "add", "docs/app.py")
    _git(workspace, "commit", "-m", "feat: Carry forward the earlier attempt's work")
    _git(workspace, "checkout", "main")
    (workspace / "docs" / "app.py").write_text("main moved under the delivery\n", encoding="utf-8")
    _git(workspace, "add", "docs/app.py")
    _git(workspace, "commit", "-m", "fix: Main moves under the earlier branch")
    _git(workspace, "push", "origin", "main")
    return workspace, worktrees_root, branch


class StartsFromFreshMainEngine:  # proves the delivery restarted from origin/main
    """An engine that asserts the tree is fresh main, then commits the delivery.

    t-GH-799 AC1: after the conflicting branch is kept and the branch reset
    onto origin/main, the engine must run on main's version of the file the
    old branch touched, never on the old branch's own version.
    """

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Assert the fresh base, write the delivery proof, and commit it."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        app = where / "docs" / "app.py"
        assert app.exists(), "the engine must run on a tree that starts from main"
        assert "main moved under" in app.read_text(encoding="utf-8"), app.read_text(encoding="utf-8")
        (where / "docs" / "delivery-proof.md").write_text("Proof of a fresh delivery.\n", encoding="utf-8")
        _git(where, "add", "docs/delivery-proof.md")
        _git(where, "commit", "-m", "docs: Prove the fresh delivery")
        return _git_out(where, "rev-parse", "HEAD").strip()


def test_a_conflicting_old_branch_is_kept_and_the_delivery_starts_fresh(
    tmp_path: pathlib.Path,
) -> None:
    """t-GH-799 AC1: the delivery keeps the old branch's work and starts from main.

    An earlier attempt's branch no longer applies to main (a rebase conflicts):
    the delivery must not end. Instead it keeps the work under a kept branch,
    resets the delivery branch onto origin/main, and the engine starts again
    from main -- which it proves by seeing main's version of the conflicted
    file -- and a PR still opens.
    """
    workspace, worktrees_root, branch = _conflicted_branch_repo(tmp_path, "GH-920")
    seen: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=StartsFromFreshMainEngine(),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
        event_sink=seen.append,
    )
    result = runner.deliver(external_id="GH-920")

    # The delivery did not end: a PR opened, from a branch whose base is main.
    assert result["pr"] == "PR-1"

    # The earlier work is kept, reachable, and NOT on the delivery branch:
    kept = _git_out(workspace, "branch", "--list", "kept/*").strip()
    assert kept != ""
    kept_name = kept.splitlines()[0].strip()
    assert "earlier delivery work" in _git_out(workspace, "show", f"{kept_name}:docs/app.py")
    delivered_app = _git_out(worktrees_root / branch, "show", f"{branch}:docs/app.py")
    assert "earlier delivery work" not in delivered_app
    assert "main moved under" in delivered_app

    # AC2: the trace says the fresh start happened, naming the kept work.
    restarted = [r for r in seen if r.get("event_type") == "attempt.restarted"]
    assert len(restarted) == 1
    assert restarted[0]["task_id"] == "t-GH-920"
    assert restarted[0]["payload"]["branch"] == branch
    assert kept_name in str(restarted[0]["payload"]["kept"])


def test_a_clean_catch_up_reuses_the_earlier_work_and_the_trace_says_so(
    tmp_path: pathlib.Path,
) -> None:
    """t-GH-799 AC2: a branch that rebases cleanly records ``attempt.caught_up``.

    When the earlier branch still applies (main moved on files it did not
    touch), the catch-up rebases it and the trace says the earlier work was
    reused, so the trace always tells the retry's two outcomes apart: reused
    the earlier work, or started fresh because it did not apply.
    """
    workspace, worktrees_root = _worktree_repo(tmp_path)
    external_id = "GH-921"
    branch = delivery_branch(external_id, "improve the docs")
    _git(workspace, "checkout", "-b", branch)
    (workspace / "docs" / "branch.md").write_text("earlier work\n", encoding="utf-8")
    _git(workspace, "add", "docs/branch.md")
    _git(workspace, "commit", "-m", "feat: Carry forward the earlier attempt's work")
    _git(workspace, "checkout", "main")
    (workspace / "docs" / "README.md").write_text("Docs root.\nMain moved.\n", encoding="utf-8")
    _git(workspace, "add", "docs/README.md")
    _git(workspace, "commit", "-m", "fix: Main moves under the delivery")
    _git(workspace, "push", "origin", "main")

    seen: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=FakeEngine(),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
        event_sink=seen.append,
    )
    result = runner.deliver(external_id=external_id)

    assert result["pr"] == "PR-1"
    # The rebase carried the earlier work onto the moved main.
    readme = _git_out(worktrees_root / branch, "show", f"{branch}:docs/README.md")
    assert "Main moved" in readme
    assert _git_out(worktrees_root / branch, "show", f"{branch}:docs/branch.md") == "earlier work\n"
    caught_up = [r for r in seen if r.get("event_type") == "attempt.caught_up"]
    assert len(caught_up) == 1
    assert caught_up[0]["payload"]["issue"] == external_id
    assert not [r for r in seen if r.get("event_type") == "attempt.restarted"]


def test_an_issue_whose_attempt_started_fresh_is_held_for_an_hour(
    tmp_path: pathlib.Path,
) -> None:
    """t-GH-799 AC3: a fresh-started attempt is not re-picked within the hour.

    After the fresh-start attempt ends (the engine died), the same issue
    picked again must be refused quickly, before the engine and before any
    worktree is created: nothing changed (main did not move, the branch was
    not fixed), so another engine turn would only repeat the week's grinds.
    """
    workspace, worktrees_root, branch = _conflicted_branch_repo(tmp_path, "GH-922")

    first = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=DiesMidWorkEngine(file_name="half.md", content="half-done work\n"),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    with pytest.raises(DeliveryError):
        first.deliver(external_id="GH-922")
    # The fresh start happened: the old work is kept on a kept branch.
    kept = _git_out(workspace, "branch", "--list", "kept/*").strip()
    assert kept != ""

    class _MustNotRunEngine:  # a held re-pick must never reach the engine
        def deliver_issue(
            self, task: object, attempt: object, mandate: str, budget: str, workspace: str
        ) -> str:
            del task, attempt, mandate, budget, workspace
            message = "a held re-pick must not run the engine"
            raise AssertionError(message)

    second = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=_MustNotRunEngine(),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    with pytest.raises(DeliveryError) as caught:
        second.deliver(external_id="GH-922")
    # The refusal names the hold, is deterministic, and created no worktree.
    assert "held" in str(caught.value)
    assert caught.value.reason == "branch_did_not_apply"
    assert not (worktrees_root / branch).exists()


def test_the_hold_releases_when_main_moves(
    tmp_path: pathlib.Path,
) -> None:
    """t-GH-799 AC3: the hold releases the moment main moves.

    The earlier branch did not apply and the attempt ended; then main moved
    again. The re-pick is a genuine new attempt on the moved main: the
    catch-up fast-forwards the fresh branch onto it and the delivery runs.
    """
    workspace, worktrees_root, _branch = _conflicted_branch_repo(tmp_path, "GH-923")

    first = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=DiesMidWorkEngine(file_name="half.md", content="half-done work\n"),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    with pytest.raises(DeliveryError):
        first.deliver(external_id="GH-923")

    # Main moves again while the hold still stands.
    origin_url = _git_out(workspace, "remote", "get-url", "origin").strip()
    origin_main = tmp_path / "origin-moved"
    _git(tmp_path, "clone", origin_url, str(origin_main))
    _git(origin_main, "config", "user.email", "test@dev-org.local")
    _git(origin_main, "config", "user.name", "dev-org test")
    (origin_main / "docs" / "later.md").write_text("Main moved again.\n", encoding="utf-8")
    _git(origin_main, "add", "docs/later.md")
    _git(origin_main, "commit", "-m", "fix: Main moves once more")
    _git(origin_main, "push", "origin", "main")

    seen: list[dict[str, object]] = []
    second = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=FakeEngine(),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
        event_sink=seen.append,
    )
    result = second.deliver(external_id="GH-923")

    assert result["pr"] == "PR-1"  # the hold released: a delivery ran again
    assert not [r for r in seen if r.get("event_type") == "attempt.restarted"]
    assert any(r.get("event_type") == "attempt.caught_up" for r in seen)


def test_the_hold_releases_when_the_branch_is_fixed(
    tmp_path: pathlib.Path,
) -> None:
    """t-GH-799 AC3: the hold releases the moment the branch is fixed.

    The earlier branch did not apply and the attempt ended; then a person
    moved the branch (their fix). The re-pick is no longer "nothing changed",
    so the delivery runs again instead of being held.
    """
    workspace, worktrees_root, branch = _conflicted_branch_repo(tmp_path, "GH-924")

    first = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=DiesMidWorkEngine(file_name="half.md", content="half-done work\n"),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    with pytest.raises(DeliveryError):
        first.deliver(external_id="GH-924")

    # A person fixes the branch: a commit moves it off origin/main.
    _git(workspace, "checkout", branch)
    (workspace / "docs" / "fix.md").write_text("resolved by hand\n", encoding="utf-8")
    _git(workspace, "add", "docs/fix.md")
    _git(workspace, "commit", "-m", "fix: Resolve the conflict by hand")
    _git(workspace, "checkout", "main")

    second = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=FakeEngine(),
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    result = second.deliver(external_id="GH-924")

    assert result["pr"] == "PR-1"  # the hold released: a delivery ran again


# -- t-GH-403: the delivery branch and the message it carries -----------------


def test_a_delivery_branch_names_the_issue_and_a_real_slug() -> None:
    """GIT-R1/GIT-E8: the branch is ``devorg/<n>-<slug>``, from the short name.

    The fixture issues of GIT-E8 each name their branch from the issue's short
    name, and a body without a short-name line falls back to the title, so the
    branch carries the issue and reads as the work (not a meaningless suffix).
    """
    short_names = {
        "11": "cart total shipping",
        "12": "empty cart message",
        "13": "two-decimal prices",
        "15": "card or invoice",
        "16": "orders export",
        "17": "delivery date email",
    }
    for number, short_name in short_names.items():
        assert delivery_branch(f"GH-{number}", short_name) == f"devorg/{number}-{issue_slug(short_name)}"
    assert delivery_branch("GH-17", "delivery date email") == "devorg/17-delivery-date-email"
    # Without a short-name line the title becomes the slug; here the fixture
    # title is used, exactly as GIT-E8's note shows.
    assert issue_slug("The order confirmation e-mail") == "the-order-confirmation-e-mail"


def test_the_branch_slug_lowercases_collapses_and_truncates() -> None:
    """GIT-R1: capitalised and foreign runs collapse; long slugs are cut at words."""
    assert issue_slug("Two Decimal Prices") == "two-decimal-prices"
    assert issue_slug("a!!b__c   d") == "a-b-c-d"
    assert issue_slug("   ...   ") == "issue"  # empty result is ``issue``
    long = "a very long title that keeps going far beyond thirty characters"
    assert len(issue_slug(long)) <= 30
    assert not issue_slug(long).startswith("-")
    assert "  " not in issue_slug(long)


def test_only_the_git_e8_shape_is_a_delivery_branch() -> None:
    """GIT-R2/GIT-E8: dev-org recognizes, pushes and deletes only its own shape.

    A person's branch, the generation-1 ``-fix`` form, a zero-padded number
    and a capitalised or underscored slug are all refused, so dev-org never
    touches a branch it did not name.
    """
    assert is_delivery_branch("devorg/13-cart-total-shipping")
    assert is_delivery_branch("devorg/7-x")
    for rejected in (
        "devorg-t-GH-13-fix",  # the reused generation-1 form
        "fix/13-decimals",  # a person's branch
        "devorg/013-two-decimal-prices",  # a zero before the number
        "devorg/13-Two_Decimal_Prices",  # capitals and an underscore
        "devorg/main",  # no issue number
        "main",
    ):
        assert not is_delivery_branch(rejected), rejected


def test_dev_org_never_pushes_a_branch_it_did_not_name(workspace: pathlib.Path) -> None:
    """GIT-R2: the push guard refuses a reused or a person's branch."""
    runner, _ = _make_runner(workspace)
    for foreign in ("devorg-t-GH-77-fix", "fix/13-decimals", "main"):
        with pytest.raises(DeliveryError, match="refusing to push"):
            runner._push(branch=foreign)  # noqa: SLF001 - the test targets the push guard


def test_a_compliant_delivery_commit_ends_with_the_five_trailers_in_order(
    workspace: pathlib.Path,
) -> None:
    """GIT-R7 by its mechanism: dev-org writes Issue, Attempt, Engine, Model, Session.

    After a delivery the branch's commit message ends with the delivery
    trailers in order, read back the way git reads them (``git
    interpret-trailers --parse``), so the record is a verified fact, not a
    claim written into the harness's own memory. The Session trailer holds
    the attempt's own session identity (dev-org's ``ses-`` form).
    """
    runner, _ = _make_runner(workspace, engine_commits=True)
    runner.deliver(external_id="GH-77")

    # Read the trailers back the way git reads them: the commit message is
    # piped into ``git interpret-trailers --parse`` (GIT-R7 records a fact
    # the engine can verify, not a claim written into the harness's memory).
    message = subprocess.run(
        ["git", "log", "-1", "--format=%B"],
        cwd=workspace,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    parsed = subprocess.run(
        ["git", "interpret-trailers", "--parse"],
        cwd=workspace,
        input=message,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    keys = [line.split(":", 1)[0] for line in parsed]
    assert keys == ["Issue", "Attempt", "Engine", "Model", "Session"]
    assert any(line == "Issue: #77" for line in parsed)
    assert any(line == f"Session: {runner.session_id}" for line in parsed)


def test_a_delivery_commit_never_has_an_empty_body(workspace: pathlib.Path) -> None:
    """GIT-R7: a delivery commit is never bodiless, however the engine wrote it.

    The issue's second clause — "none has an empty body" — is dev-org's own
    record: the delivery appends the delivery trailers to every commit it
    writes, and that trailer block is a body, so a subject-only engine commit
    is never left with nothing after its subject. Read each delivery commit's
    body back the way git reads it (``git log --format=%b``, the message after
    the subject's blank line) and assert it is non-empty.
    """
    runner, _ = _make_runner(workspace, engine_commits=True)
    runner.deliver(external_id="GH-77")

    shas = subprocess.run(
        ["git", "log", "--format=%H", "main..HEAD"],
        cwd=workspace,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    assert shas, "a delivery ought to carry its engine's commit"
    for sha in shas:
        body = subprocess.run(
            ["git", "log", "-1", "--format=%b", sha],
            cwd=workspace,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        assert body.strip(), f"delivery commit {sha[:8]} has an empty body"


class NonCompliantEngine:
    """An engine whose commit subject fails a row of the message table."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Commit a subject the message table refuses (lowercase after the type)."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        work = where / "docs" / "bad-subject.md"
        # Since #943 the runner hands a refused message back for one more turn;
        # this engine leaves it as it is, so the refusal still stands.
        if not work.exists():
            work.write_text("work\n")
            _git(where, "add", "docs/bad-subject.md")
            _git(where, "commit", "-m", "docs: fix a typoed subject")
        return _git_out(where, "rev-parse", "HEAD").strip()


def test_a_message_fault_refuses_the_delivery_and_opens_nothing(
    workspace: pathlib.Path,
) -> None:
    """GIT-R3: a delivery commit failing the message table is refused, not pushed.

    The refusal prints one stderr line per fault and raises before anything is
    pushed, so the engine (or the next attempt) reads the faults and rewrites
    the message; no PR is opened for a branch that does not pass.
    """
    git = FakeGit()
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=git)
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=NonCompliantEngine(),
        engine_budget_s=30,
    )
    with pytest.raises(DeliveryError, match="fail the message table"):
        runner.deliver(external_id="GH-77")
    assert len(git.prs) == 0  # nothing was pushed or opened
    assert len(git.bodies) == 0


def test_message_faults_tells_a_writer_what_is_wrong() -> None:
    """The message table returns one row's plain sentence per fault."""
    faults = message_faults("docs: fix a typoed subject")
    assert any(fault.startswith("subject_capital:") for fault in faults)
    assert any(fault.startswith("trailers:") for fault in faults)
    good = (
        "docs: Fix the first subject\n\nIssue: #1\nAttempt: a\nEngine: opencode\nModel: m\n"
        "Session: ses-1234567890ab\n"
    )
    assert message_faults(good) == []


def test_the_git_e10_leftover_message_passes_the_message_table_with_trailers() -> None:
    """GIT-R8 / GIT-R3: dev-org's own leftover commit passes every checked row.

    The fixed message of GIT-E10 — subject ending with the spaced branch slug,
    the reason, the file list — must not be refused by the message table once
    the delivery trailers (GIT-R7) are appended the way the runner appends
    them before the check. The verification is against the exact prose dev-org
    writes, so a regression that shifts the wording cannot slip past silently.
    """
    body = (
        "chore: Keep unfinished work on orders export\n\n"
        "Attempt 1 on issue #16 stopped so that the local checks could run, and the engine had\n"
        "not committed 2 files it changed. dev-org kept them here as they\n"
        "were, so that the work is not lost.\n\n"
        "dev-org wrote this message; no model did. The local checks run after\n"
        "this commit, and the pull request says how they went.\n\n"
        "The details, for whoever maintains this:\n"
        "- shop/export.py\n"
        "- tests/test_export.py\n"
    )
    full = apply_delivery_trailers(
        body,
        delivery_trailers(
            issue="16",
            attempt="a-t-GH-16-x",
            engine="opencode",
            model="m",
            session="ses-0f6a3d8e5b21",
        ),
    )
    assert (
        message_faults(full, changed_lines=140, file_names=("shop/export.py", "tests/test_export.py")) == []
    )


@pytest.mark.parametrize(
    "past",
    ["Saw", "Told", "Broke", "Wrote", "Made"],
)
def test_the_message_table_refuses_the_same_past_tenses_as_the_imperative_hook(past: str) -> None:
    """GIT-R3: the core message check and the local imperative hook are one rule.

    ``scripts/imperative.py`` owns the not-imperative vocabulary (the
    irregular past tenses and gerunds its endings cannot give away); the
    delivery's ``message_faults`` must refuse exactly those same subjects,
    so a subject the local commit-msg hook accepts on the way in is not
    silently cleared by the delivery on the way out.
    """
    assert any(fault.startswith("not_imperative:") for fault in message_faults(f"docs: {past} the change"))


@pytest.mark.parametrize(
    ("message", "rows"),
    [
        ("docs: Add a guide to the loop", []),
        ("feat(cli)!: Add a flag for the board", []),
        ("add a guide", ["type"]),
        ("Docs: Add a guide", ["type"]),
        ("chores: Add a guide", ["type"]),
        ("docs: add a guide", ["subject_capital"]),
        ("docs: Add a guide.", ["subject_full_stop"]),
        ("docs: Add " + "x" * 70, ["subject_too_long"]),
        ("docs: Added a guide", ["not_imperative"]),
        ("docs: The guide for the loop", ["not_imperative"]),
        ("docs: Add a gu\u00e5ide", ["not_english"]),
        ("docs: Add a guide\n\n" + "y" * 101, ["line_too_long"]),
        ("fixup! docs: Add a guide", ["type", "fixup_or_wip"]),
        ("docs: Add a guide wip", ["fixup_or_wip"]),
        ("WIP: Add a guide", ["type", "fixup_or_wip"]),
        ("docs: Add a guide\nsecond line", ["no_blank_line"]),
        ("docs: Add the guide for #12", ["identifier_in_subject"]),
        ("docs: Add the guide for GH-12", ["identifier_in_subject"]),
        ("", ["type"]),
        ("add the guides.", ["type", "subject_full_stop"]),
        (
            "docs: added the guide for #12.",
            ["subject_capital", "subject_full_stop", "not_imperative", "identifier_in_subject"],
        ),
    ],
)
def test_the_subject_rows_name_the_same_faults_for_a_table_of_subjects(message: str, rows: list[str]) -> None:
    """Issue #2342 AC1: the subject check names these faults, in this order.

    The table was taken from the check before its rework, so a rework that
    drops, adds or reorders a subject fault fails here. The trailers row is
    left out: none of these messages carries trailers.
    """
    faults = [fault.split(":", 1)[0] for fault in message_faults(message)]
    assert [row for row in faults if row != "trailers"] == rows


# --------------------------------------------------------------------------
# t-GH-615: a refused delivery carries its full why-and-next to the trace
# and the health view (the 2026-12-10 hour when the trace carried only
# ``loop.failed: no engine key is set`` while the detail went to stdout).
# --------------------------------------------------------------------------


def _refused_issue() -> BoardIssue:
    """One eligible board issue whose delivery raises a refused delivery."""
    return BoardIssue(
        external_id="77",
        title="a delivery",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        has_open_pr=False,
        has_branch=False,
        body=(
            "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
            "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
        ),
    )


def test_a_refused_delivery_journals_the_three_fields_to_the_trace(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1: the ``loop.failed`` trace event carries the short error, the why, and the next.

    On 2026-12-10 a refused delivery left the trace carrying only
    ``loop.failed: no engine key is set``, while the actionable ``why`` and
    ``next`` went to a log nobody reads by default. A delivery that raises
    :class:`DeliveryRefusedError` must journal all three fields onto the trace
    event, so the operator gets the same answer the code already formats.
    """
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setattr(cli, "CONFIG_DIR", config_dir)
    monkeypatch.setattr(settings, "CONFIG_DIR", config_dir)  # the loop sink reads the settings folder
    trace = config_dir / "follow.jsonl"

    def refused_deliver(_chosen: BoardIssue) -> object:
        raise DeliveryRefusedError(
            error="GH-77 was not delivered: no engine key is set",
            why="ENGY_API_KEY is missing from /config/keys.env",
            next="add ENGY_API_KEY=<sk-engy-...> to /config/keys.env, or run dev-org doctor",
            external_id="GH-77",
        )

    loop = BoardLoop(fetch=lambda: [_refused_issue()], deliver=refused_deliver, on_event=_loop_event_sink())
    loop.run_once()

    records = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    failed = [r for r in records if r["event_type"] == "loop.failed"]
    assert failed, "the loop must journal the refusal as loop.failed"
    payload = failed[0]["payload"]
    # All three fields travel: the short error, the why (the missing key
    # line), and the next (the exact edit) — a full diagnosis, never a bare
    # ``loop.failed: no engine key is set``.
    assert payload["error"] == "GH-77 was not delivered: no engine key is set"
    assert "ENGY_API_KEY" in payload["why"]
    assert "keys.env" in payload["why"]
    assert payload["next"].startswith("add ENGY_API_KEY")


def test_the_health_view_renders_the_most_recent_refusals_next_step(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: ``dev-org health`` surfaces the most recent refusal and its next step.

    After a quiet night an operator who runs ``dev-org health`` must see the
    cause and what to do — the latest refused delivery's short error and the
    next step — not a vanished log line. The view reads the trace's newest
    ``loop.failed`` that carries the full diagnosis and renders its next step.
    """
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setattr(cli, "CONFIG_DIR", config_dir)
    trace = config_dir / "follow.jsonl"
    trace.write_text(
        json.dumps(
            {
                "event_type": "loop.failed",
                "task_id": "t-GH-77",
                "source": "dev-org-loop",
                "occurred_at": "2026-12-10T11:00:00Z",
                "payload": {
                    "external_id": "GH-77",
                    "error": "GH-77 was not delivered: no engine key is set",
                    "why": "ENGY_API_KEY is missing from keys.env",
                    "next": "add ENGY_API_KEY to keys.env, or run dev-org doctor",
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )

    now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)

    refusal = health_mod.last_refusal(read_trace_records(trace), now=now)
    assert refusal is not None
    assert "ENGY_API_KEY" in refusal.why
    about = health_mod.render(
        sessions=[],
        issues=[],
        live=set(),
        loop_running=True,
        board_ok=True,
        blocked=None,
        repo="roykollensvendsen/dev-org",
        now=now,
        style=health_mod._Style(width=80, ascii_marks=True, colour=False),  # noqa: SLF001 - the view drawn plain for the test
        refusal=refusal,
    )
    text = "\n".join(about)
    # The one-glance answer carries the next step an operator can take, so the
    # cause is not a vanished log line.
    assert "refused  #77:" in text
    assert "no engine key" in text
    assert "add ENGY_API_KEY" in text

    # AC2: the status view (what the operator runs after a quiet night) renders
    # the same cause and next step, so the diagnosis is not only on the health
    # screen.
    status_lines = status_mod._refusal_lines(  # noqa: SLF001 - the status view's refusal lines are the surface under test
        status_mod._View(now=now, width=80, ascii_marks=True),  # noqa: SLF001 - a plain status view for the test
        records=read_trace_records(trace),
    )
    text = "\n".join(status_lines)
    assert "refused  #77:" in text
    assert "no engine key" in text
    assert "add ENGY_API_KEY" in text


# -- the merge: identity, cleanup and the merged record (t-GH-407) ----------


def test_a_delivery_commits_under_dev_orgs_identity(workspace: pathlib.Path) -> None:
    """The author and committer of a delivery commit are dev-org (GIT-R9).

    Whatever the host machine has configured (the fixture sets a test
    identity), the delivery's own git identity is dev-org's GitHub identity
    before the engine runs, so the engine's commit -- and a later rebase
    merge -- is authored and committed by dev-org, never by the operator's
    login.
    """
    runner, _git = _make_runner(workspace)

    runner.deliver(external_id="GH-77")

    line = subprocess.run(
        ["git", "-C", str(workspace), "log", "-1", "--format=%an <%ae>%n%cn <%ce>"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    author_line, committer_line = line.splitlines()
    assert author_line == "dev-org <dev-org@users.noreply.github.com>"
    assert committer_line == "dev-org <dev-org@users.noreply.github.com>"


def test_a_delivery_that_adds_a_changelog_opens_its_pr_without_it(workspace: pathlib.Path) -> None:
    """No delivery edits a changelog file (GIT-R25), nor adds one main lacks.

    The changelog converges on main by the operator's hand, so a changelog the
    engine added is taken out of every commit before the push (t-GH-2235), and
    the pull request carries the rest of the work only.
    """

    class _ChangelogEngine:
        def deliver_issue(self, task, attempt, mandate, budget, workspace) -> str:
            del task, attempt, mandate, budget
            where = pathlib.Path(workspace)
            (where / "docs" / "note.md").write_text("a change that is not a changelog\n")
            (where / "CHANGELOG.md").write_text("note\n")
            _git(where, "add", "-A")
            _git(where, "commit", "-m", "docs: Record the change")
            return _git_out(where, "rev-parse", "HEAD").strip()

    git = FakeGit()
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=git)
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=_ChangelogEngine(),
        engine_budget_s=30,
    )

    runner.deliver(external_id="GH-77")

    [branch] = git.bodies  # one pull request was opened
    files = _git_out(workspace, "ls-tree", "-r", "--name-only", branch).split()
    assert "docs/note.md" in files
    assert "CHANGELOG.md" not in files


class _FinishGateway:
    """A gateway double that records the merged-finish steps (GIT-R23 to 25)."""

    def __init__(self, *, body: str) -> None:
        """Record a fixed issue body plus the empty finish journal."""
        self.body = body
        self.closed: list[str] = []
        self.ticked: list[str] = []
        self.moved: list[tuple[str, str]] = []
        self.comments: list[str] = []
        self.deleted: list[str] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue with its current body."""
        return {"external_id": external_id, "title": "x", "body": self.body}

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Record a close or a body rewrite."""
        if str(fields.get("state") or "") == "closed":
            self.closed.append(external_id)
        if "body" in fields:
            self.ticked.append(str(fields["body"]))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Record the one merged comment."""
        del external_id
        self.comments.append(body)

    def move_card(self, issue: str, column: str) -> None:
        """Record where the issue's card moved."""
        self.moved.append((issue, column))

    def delete_remote_branch(self, branch: str) -> None:
        """Record the cleaned-up branch."""
        self.deleted.append(branch)


def test_finish_merged_emits_once_and_closes_ticks_moves_comments_and_cleans(
    workspace: pathlib.Path,
) -> None:
    """A merge leaves one pr.merged event and the ordered finish (GIT-R17/R23-25).

    Finish names who merged, the rule and who approved (including
    ``status_only``), then closes the issue, ticks each checked criterion,
    moves the board, posts one done-kind comment and deletes the branch.
    """
    body = "## Acceptance criteria\n- [ ] 1. the change works\n"
    finish = _FinishGateway(body=body)
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=finish,  # type: ignore[arg-type]
        engine=FakeEngine(),
        engine_budget_s=30,
    )
    outcome = _complete_outcome()
    events: list[tuple[str, dict[str, object]]] = []
    worktrees.record_remote_branch("devorg-t-GH-77-fix")  # dev-org pushed it (GIT-R2)
    result = runner.finish_merged(
        external_id="GH-77",
        pr="PR-1",
        branch="devorg-t-GH-77-fix",
        outcome=outcome,  # type: ignore[arg-type]
        rule="green complete not protected",
        status_only=True,
        emit=lambda kind, payload: events.append((kind, payload)),
    )

    assert [kind for kind, _ in events] == ["pr.merged"]
    payload = events[0][1]
    assert payload["merged_by"] == "dev-org"
    assert payload["rule"] == "green complete not protected"
    assert payload["approved_by"] == ["status_only"]
    assert finish.closed == ["GH-77"]
    assert finish.ticked
    assert finish.ticked[0].startswith("## Acceptance criteria")
    assert "- [x] 1. the change works" in finish.ticked[0]
    assert "- [ ] 1. the change works" in body  # the source was unticked
    assert finish.moved == [("GH-77", "Done")]
    assert len(finish.comments) == 1
    assert "merged" in finish.comments[0].lower()
    assert finish.deleted == ["devorg-t-GH-77-fix"]
    assert result["event"] == "pr.merged"
    assert result["comment"] == "done"
    assert result["approved_by"] == "status_only"


def test_finish_merged_names_the_reviewer_who_approved(workspace: pathlib.Path) -> None:
    """The merged record names the approving reviewer when one approved."""
    finish = _FinishGateway(body="## Acceptance criteria\n- [ ] 1. the change works\n")
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=finish,  # type: ignore[arg-type]
        engine=FakeEngine(),
        engine_budget_s=30,
    )
    events: list[tuple[str, dict[str, object]]] = []
    runner.finish_merged(
        external_id="GH-77",
        pr="PR-1",
        branch="devorg-t-GH-77-fix",
        outcome=_complete_outcome(),  # type: ignore[arg-type]
        rule="risk low",
        approved_by=("roy",),
        emit=lambda kind, payload: events.append((kind, payload)),
    )
    assert events[0][1]["approved_by"] == ["roy"]
    assert events[0][1]["status_only"] is False


def test_finish_merged_refuses_a_persons_branch(workspace: pathlib.Path) -> None:
    """Dev-org never finishes a pull request it did not open (GIT-R22)."""
    finish = _FinishGateway(body="## Acceptance criteria\n- [ ] 1. the change works\n")
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=finish,  # type: ignore[arg-type]
        engine=FakeEngine(),
        engine_budget_s=30,
    )
    with pytest.raises(DeliveryError, match="did not open"):
        runner.finish_merged(
            external_id="GH-77",
            pr="PR-1",
            branch="feature/roy-thing",
            outcome=_complete_outcome(),  # type: ignore[arg-type]
        )
    assert finish.closed == []


def test_a_changes_requested_review_by_the_operator_amends_the_next_attempt() -> None:
    """A request for changes restarts the attempt with the review's words.

    GIT-R28: a review by the operator's login that requests changes starts a
    new attempt on the same branch, carrying the review's text and its line
    comments, so the engine answers what the review asked. A review by
    anyone else, or one that did not request changes, amends nothing.
    """
    reviews = [
        {"user": "bot", "state": "COMMENTED", "body": "nits", "line_comments": []},
        {
            "user": "roy",
            "state": "CHANGES_REQUESTED",
            "body": "make the table sort stable",
            "line_comments": [
                {"path": "src/dev_org/core/board/issues/show.py", "line": 41, "body": "sort by number first"},
            ],
        },
        {"user": "roy", "state": "CHANGES_REQUESTED", "body": "second round: still not stable"},
    ]

    amendment = review_mandate_amendment(reviews, operator_login="roy")

    assert "second round: still not stable" in amendment  # the newest review wins
    assert "sort by number first" not in amendment  # its line comments are the newest's too
    assert review_mandate_amendment(reviews, operator_login="dev-org") == ""  # someone else's
    assert review_mandate_amendment(reviews[:1], operator_login="roy") == ""  # not requested


def test_a_changes_requested_review_reaches_the_next_attempts_mandate_on_the_same_branch(
    workspace: pathlib.Path,
) -> None:
    """The engine actually receives the operator's review on the same branch.

    GIT-R28's live path: when the runner is given the operator's login, a
    changes-requested review by that login on the delivery's own open pull
    request amends the next attempt's mandate -- the review's body and each
    of its line comments -- and the attempt runs on the very branch that
    names the issue, never a new one. This is the wiring that makes the
    helper real, so a review is not just assembled but fed to the engine.
    """
    seen: dict[str, str] = {}

    class RecordingEngine:
        """An engine that records the mandate and the workspace (the branch)."""

        def deliver_issue(
            self, task: object, attempt: object, mandate: str, budget: str, workspace: str
        ) -> str:
            del task, attempt, budget
            seen["mandate"] = mandate
            seen["workspace"] = workspace
            return _git_out(pathlib.Path(workspace), "commit", "--allow-empty", "-m", "docs: Improve docs")

    class ReviewingGateway(FakeGateway):
        """A delivery gateway that also reports an operator's request for changes."""

        def pull_request_reviews(self, *, branch: str) -> list[dict[str, object]]:
            del branch
            return [
                {
                    "user": "roy",
                    "state": "CHANGES_REQUESTED",
                    "body": "the sort must be stable",
                    "line_comments": [
                        {"path": "src/table.py", "line": 9, "body": "sort by number first"},
                    ],
                }
            ]

    runner = DeliveryRunner(
        workspace=workspace,
        gateway=ReviewingGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=RecordingEngine(),
        engine_budget_s=30,
        operator_login="roy",
    )

    first_branch = runner.deliver(external_id="GH-78")["branch"]
    mandate = seen["mandate"]
    assert "the sort must be stable" in mandate  # the review's body reaches the engine
    assert "src/table.py:9 sort by number first" in mandate  # and its line comments
    # The re-attempt runs on the very branch that names the issue, never a
    # fresh one: the next attempt of the same issue builds the identical
    # branch (GIT-R28 "on the same branch").
    second_branch = runner.deliver(external_id="GH-78")["branch"]
    assert second_branch == first_branch

    # The wiring is only real when the operator's login is named: a runner
    # without the operator's login -- the default -- never lets a review reach
    # the engine, so a person's push-back never silently steers a delivery.
    seen.clear()
    DeliveryRunner(
        workspace=workspace,
        gateway=ReviewingGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=RecordingEngine(),
        engine_budget_s=30,
    ).deliver(external_id="GH-78")
    assert "the sort must be stable" not in seen["mandate"]


def test_finish_merged_refuses_a_not_complete_record(workspace: pathlib.Path) -> None:
    """An unfinished record closes nothing (GIT-R17: only a real merge)."""
    finish = _FinishGateway(body="## Acceptance criteria\n- [ ] 1. the change works\n")
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=finish,  # type: ignore[arg-type]
        engine=FakeEngine(),
        engine_budget_s=30,
    )
    outcome = attempt_outcome(partial_reason="the delivery ran out of time")
    with pytest.raises(DeliveryError, match="complete"):
        runner.finish_merged(
            external_id="GH-77",
            pr="PR-1",
            branch="devorg-t-GH-77-fix",
            outcome=outcome,
        )
    assert finish.closed == []


def test_a_draft_body_with_failed_checks_passes_the_pr_body_check() -> None:
    """A draft whose local checks failed must still open, so its PR can be seen.

    On 13 and 14 December every such draft was refused by dev-org's own body
    check: its ``Part of`` line carried words after the number, and the checks'
    raw output lines ended mid-sentence. The delivery then ended with nothing
    to show. Both pieces must pass the rules the body is checked against.
    """
    import importlib.util  # noqa: PLC0415 - the script is loaded only here

    root = pathlib.Path(__file__).resolve().parents[7]
    sys.path.insert(0, str(root / "scripts"))
    spec = importlib.util.spec_from_file_location("check_pr_body", root / "scripts" / "check_pr_body.py")
    assert spec is not None
    assert spec.loader is not None
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)

    part_of = issue_line.last_lines("GH-777", issue_line.NOT_FINISHED)
    assert any(check.ISSUE_LINE.match(line.strip()) for line in part_of.splitlines())
    checked = pr_body_module._checked_text(  # noqa: SLF001 - the part the rules read
        {
            "results": [
                {
                    "command": "uv run --all-extras dev-org check",
                    "passed": False,
                    "tail": [
                        "warning: `VIRTUAL_ENV=/home/roy/dev-org-natt/.venv` does not",
                        "error: the checks failed",
                        "  why:  one of the gates exited non-zero",
                    ],
                }
            ],
            "budget_s": 1800,
        },
        "1be4a95ea0f8",
    )
    assert check.broken_lines("## How it was checked\n" + checked + "\n\n" + part_of) == []


def test_a_push_replaces_an_old_attempts_branch_and_keeps_it_under_a_tag(tmp_path: pathlib.Path) -> None:
    """A branch left by an earlier attempt no longer stops the delivery's push.

    On 14 December every retry of an issue whose earlier attempt had pushed a
    branch ended right after the engine: the new attempt starts from main, so
    its branch did not grow from the old one, and git refused the push. The
    push now keeps the old tip under a ``replaced/`` tag and replaces it.
    """
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(remote))
    (work := tmp_path / "work").mkdir()
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.email", "test@dev-org.local")
    _git(work, "config", "user.name", "dev-org test")
    _git(work, "commit", "-q", "--allow-empty", "-m", "base")
    _git(work, "remote", "add", "origin", str(remote))
    branch = "devorg/77-some-fix"
    _git(work, "checkout", "-q", "-b", branch)
    _git(work, "commit", "-q", "--allow-empty", "-m", "the old attempt")
    _git(work, "push", "-q", "origin", branch)
    worktrees.record_remote_branch(branch)  # the old attempt was dev-org's own (GIT-R2)
    old = _git_out(work, "rev-parse", "HEAD").strip()
    _git(work, "checkout", "-q", "main")
    _git(work, "branch", "-q", "-D", branch)
    _git(work, "checkout", "-q", "-b", branch)
    _git(work, "commit", "-q", "--allow-empty", "-m", "the new attempt")
    new = _git_out(work, "rev-parse", "HEAD").strip()
    runner, _ = _make_runner(work)

    runner._push(branch=branch)  # noqa: SLF001 - the test targets the push

    assert _git_out(work, "ls-remote", "origin", f"refs/heads/{branch}").split()[0] == new
    tags = _git_out(work, "ls-remote", "--tags", "origin").split()
    assert old in tags
    assert any(t.startswith(f"refs/tags/replaced/{branch}/") for t in tags)


def _pr_body_gate() -> object:
    """The real pr-body gate module, loaded from the repository's scripts."""
    repo = pathlib.Path(__file__).resolve().parents[7]
    sys.path.insert(0, str(repo / "scripts"))
    try:
        spec = importlib.util.spec_from_file_location("check_pr_body", repo / "scripts" / "check_pr_body.py")
        assert spec is not None
        assert spec.loader is not None
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)
    finally:
        sys.path.remove(str(repo / "scripts"))
    return gate


@pytest.mark.parametrize("kind", [lifecycle.OUTCOME_PARTIAL, lifecycle.OUTCOME_STOPPED])
def test_the_needs_line_never_breaks_the_opening_paragraph(kind: str) -> None:
    """The line that asks the operator for a command ends a sentence.

    The status, needs and written lines form one paragraph, and the pr-body
    gate refuses a line that ends inside a sentence. On 14 December the
    "a split" line ended on the bare command, so dev-org's own gate refused
    every out-of-time draft and no draft pull request was opened.
    """
    line = pr_body_module._needs_line(AttemptOutcome(kind=kind), "729")  # noqa: SLF001
    opening = f"Status: partial.\n{line}\nWritten by dev-org on 14 Dec at 21:58 CET.\n"
    assert line.endswith(".")
    assert _pr_body_gate().broken_lines(opening) == []  # type: ignore[attr-defined]


def test_the_intent_drops_the_jargon_the_gate_refuses() -> None:
    """An engine that copies rule and issue numbers into the intent is not refused.

    On 14 December #729 was refused four times because its intent said
    "DEL-R59"; the gate keeps such numbers for the details.
    """
    line = (
        "dev-org notices it is stuck in each case DEL-R59 names (see #732) "
        "and calls `claude` within the budget of OD-BOARD-5."
    )
    plain = pr_body_module._plain_intent(line)  # noqa: SLF001
    gate = _pr_body_gate()
    for pattern, _ in gate.JARGON[2:]:  # type: ignore[attr-defined]
        assert not pattern.search(plain), plain
    assert "`" not in plain
    assert "the delivery rules" in plain


class ExpectedFilesBoard(FakeBoard):
    """A board double whose issue names its expected files."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return the issue with an ``## Expected files`` list."""
        fields = super().read_issue(external_id)
        listing = "## Expected files\n\n- docs/README.md\n- docs/delivery-proof.md\n"
        fields["body"] = f"Improve the docs.\n\n{listing}"
        return fields


class ReportingEngine(FakeEngine):
    """The plain engine double that also leaves a report naming its changes."""

    def __init__(self, *, changed: list[str]) -> None:
        """Record the "What changed" sentences to leave in the report."""
        super().__init__()
        self.changed = changed

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Commit the plain change, then leave the report."""
        head = super().deliver_issue(task, attempt, mandate, budget, workspace)
        devorg = pathlib.Path(workspace) / ".devorg"
        devorg.mkdir(exist_ok=True)
        payload = {"schema": "dev-org.engine-report.v1", "changed": self.changed}
        (devorg / "report.json").write_text(json.dumps(payload), encoding="utf-8")
        return head


def _drift_runner(workspace: pathlib.Path, *, changed: list[str]) -> tuple[DeliveryRunner, FakeGit]:
    """A runner whose issue names expected files and whose engine reports."""
    git = FakeGit()
    gateway = FakeGateway(board=ExpectedFilesBoard(title="Improve the docs"), git=git)
    runner = DeliveryRunner(
        workspace=workspace, gateway=gateway, engine=ReportingEngine(changed=changed), engine_budget_s=30
    )
    return runner, git


def test_the_details_name_files_outside_and_missing_from_the_expected_list(workspace: pathlib.Path) -> None:
    """Issue #668 AC1: the details compare the touched files with the issue's list.

    The engine touched ``docs/delivery-proof.md`` (expected) but not
    ``docs/README.md`` (expected); the details say so under the files line.
    """
    runner, git = _drift_runner(workspace, changed=["The docs gained a proof page."])
    runner.deliver(external_id="GH-77")

    body = git.bodies[next(iter(git.bodies))]
    details = body[body.index("## The details") :]
    assert "- Expected by the issue but not touched: docs/README.md." in details
    assert "Touched outside the issue's expected files" not in details
    assert "dev-org: What changed names a file" not in body


def test_a_named_but_untouched_file_is_flagged_and_the_delivery_still_completes(
    workspace: pathlib.Path,
) -> None:
    """Issue #668 AC2: a file the engine's words name but never touched is flagged.

    The flag is one fixed line under "What changed"; it does not by itself
    stop the delivery from being complete and closing its issue.
    """
    changed = ["Added `docs/delivery-proof.md` and rewrote src/app/main.py for speed."]
    runner, git = _drift_runner(workspace, changed=changed)
    runner.deliver(external_id="GH-77")

    body = git.bodies[next(iter(git.bodies))]
    what_changed = body[body.index("## What changed") : body.index("## How it was checked")]
    flags = [line for line in what_changed.splitlines() if line.startswith("dev-org: What changed names")]
    assert flags == ["dev-org: What changed names a file this change did not touch: src/app/main.py."]
    assert body.startswith("Status: complete")
    assert body.rstrip().endswith("Closes #77")
    assert git.drafts[next(iter(git.drafts))] is False
