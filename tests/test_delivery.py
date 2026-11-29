"""DeliveryRunner: a real-issue-to-real-PR delivery, proven deterministically.

The runner (src/dev_org/core/delivery.py) binds a real board/Git adapter,
a real engine, and the gateway into one delivery: read an issue, run the
engine in a working copy, wait for its commit, push, and open one PR. These
tests prove the runner's logic with a fake engine (which writes a commit)
and a fake gateway (which records the PR), so the sequencing and the
"no commit, no PR" rule are verified without any external dependency.

The live end-to-end run (real GitHub + real OpenCode) is a separate opt-in
step; this file is deterministic and always runs.
"""

from __future__ import annotations

import contextlib
import pathlib
import subprocess

import pytest

from dev_org.agents.protocol import Capabilities
from dev_org.core.delivery import DeliveryError, DeliveryRunner


class FakeGit:
    """A Git/PR double: publishes and opens one PR per branch."""

    def __init__(self) -> None:
        """Start with no PRs."""
        self.prs: dict[str, str] = {}

    def publish_branch(self, *, base: str, branch: str, commit_message: str) -> str:
        """Record the publish; the branch ref is the identifier."""
        del base, commit_message
        return branch

    def open_pr(self, *, branch: str, title: str, body: str) -> str:
        """Open one PR per branch; a duplicate returns the existing one."""
        del title, body
        existing = self.find_pr(branch=branch)
        if existing is not None:
            return existing
        number = f"PR-{len(self.prs) + 1}"
        self.prs[branch] = number
        return number

    def find_pr(self, *, branch: str) -> str | None:
        """The PR for a branch, or None."""
        return self.prs.get(branch)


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

    def open_pr(self, *, actor: str, task_id: str, branch: str, title: str, body: str) -> str:
        """Record and open one PR through the git double."""
        del actor
        self.opened.append((task_id, branch))
        return self.git.open_pr(branch=branch, title=title, body=body)


class FakeEngine:
    """An engine double: writes a commit to the working copy on start."""

    def __init__(self, *, commit: bool = True) -> None:
        """Whether the engine should actually make a commit."""
        self.commit = commit

    def start_work(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> None:
        """Write a small change and commit it, when the fake is set to.

        A repeat start (the same delivery again) commits nothing new: the
        change is already in the branch, like a real engine idling.
        """
        del task, attempt, mandate, budget
        if not self.commit:
            return
        where = pathlib.Path(workspace)
        marker = where / "docs" / "delivery-proof.md"
        if not marker.exists():
            marker.write_text("Proof of a real delivery.\n")
            _git(where, "add", "docs/delivery-proof.md")
            _git(where, "commit", "-m", "docs: deliver proof of the end-to-end delivery")


class WritesWithoutCommit:
    """An engine that writes files but never commits them, like OpenCode over ACP."""

    def start_work(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> None:
        """Write a change and leave it uncommitted for the runner to commit."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        (where / "docs" / "engine-wrote.md").write_text("Written by the engine, committed by the runner.\n")


class RecordingEngine:
    """An engine that captures the mandate it was given."""

    def __init__(self, *, commits_itself: bool = False) -> None:
        """Whether the engine commits its own work (reported as a capability)."""
        self.mandate: str | None = None
        self._commits_itself = commits_itself

    def report_capabilities(self) -> Capabilities:
        """A minimal capability report the runner asks for."""
        return Capabilities(
            version="test",
            commits_itself="supported" if self._commits_itself else "unavailable",
        )

    def start_work(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> None:
        """Record the mandate; the runner's commit safety net handles the rest."""
        del task, attempt, budget, workspace
        self.mandate = mandate


def _git(where: pathlib.Path, *args: str) -> None:
    """Run git in the working copy; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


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


def _make_runner(workspace: pathlib.Path, *, engine_commits: bool = True) -> tuple[DeliveryRunner, FakeGit]:
    """A runner bound to doubles, and its git double for assertions."""
    git = FakeGit()
    gateway = FakeGateway(board=FakeBoard(title="Improve the docs"), git=git)
    engine = FakeEngine(commit=engine_commits)
    runner = DeliveryRunner(workspace=workspace, gateway=gateway, engine=engine, engine_budget_s=30)
    return runner, git


def test_a_delivery_reads_runs_commits_and_opens_one_pr(workspace: pathlib.Path) -> None:
    runner, git = _make_runner(workspace)

    result = runner.deliver(external_id="GH-77")

    assert result["external_id"] == "GH-77"
    assert str(result["branch"]).startswith("devorg-")
    assert result["pr"] == "PR-1"
    assert len(git.prs) == 1  # one PR, not two


def test_a_delivery_commits_the_engines_uncommitted_work(workspace: pathlib.Path) -> None:
    """The runner commits an engine's uncommitted work and completes the delivery.

    OpenCode over ACP writes files but does not commit them; the runner
    must commit that work, or the delivery stalls with nothing opened.
    """
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=WritesWithoutCommit(),
        engine_budget_s=30,
    )

    result = runner.deliver(external_id="GH-81")

    assert result["pr"] == "PR-1"
    # The engine's file was committed and pushed to the branch.
    log = subprocess.run(
        ["git", "log", "--oneline", "-1"],
        cwd=workspace,
        capture_output=True,
        text=True,
        check=False,
    )
    assert "deliver" in log.stdout


def test_the_engine_is_instructed_to_make_logical_commits(workspace: pathlib.Path) -> None:
    """The engine is told to commit each logical step itself.

    A delivery is not one giant commit swept up by the runner; the mandate
    instructs the engine to commit its own logical steps.
    """
    engine = RecordingEngine(commits_itself=False)
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=engine,
        engine_budget_s=5,
    )

    # A delivery starts the engine; use a short budget so the safety net
    # kicks in after the engine records the mandate without writing.
    with contextlib.suppress(DeliveryError):
        runner.deliver(external_id="GH-82")

    assert engine.mandate is not None
    assert "git commit" in engine.mandate
    assert "one commit per logical change" in engine.mandate
    assert "never `git add -A`" in engine.mandate  # never stage everything
    assert "readable.py" in engine.mandate  # the project's own convention


def test_an_engine_that_commits_itself_is_not_told_how_to_commit(
    workspace: pathlib.Path,
) -> None:
    """An engine that commits itself gets no commit directive.

    The project's convention is its own job (section 4.1).
    """
    engine = RecordingEngine(commits_itself=True)
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=FakeGit()),
        engine=engine,
        engine_budget_s=5,
    )

    with contextlib.suppress(DeliveryError):
        runner.deliver(external_id="GH-83")

    assert engine.mandate is not None
    assert "git commit" not in engine.mandate  # no commit directive
    assert "Improve the docs" in engine.mandate  # the task mandate is intact


def test_a_delivery_with_no_engine_commit_opens_no_pr(workspace: pathlib.Path) -> None:
    runner, git = _make_runner(workspace, engine_commits=False)

    with pytest.raises(DeliveryError, match="no change"):
        runner.deliver(external_id="GH-78")

    assert len(git.prs) == 0  # nothing was opened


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
