"""DeliveryRunner: one live delivery from a real issue to a real PR.

This is the "full delivery loop in practice" the pilot describes: read a
real issue from the board, run a qualified engine in a local working copy,
and open a real PR once the engine has made a commit. It binds the real
pieces together — GitHubAdapter (board + Git), an ACP engine adapter, and
GatewayService (mandate, ownership, journal, idempotency) — instead of the
deterministic doubles.

Known boundary, stated honestly: the ACP adapter's follow_run and
deliver_result are not built yet (issue #10/#11), so the runner polls the
working copy's git history for a commit the engine made, rather than
receiving a normalized "done" event. It documents this limit rather than
pretending the engine's result channel exists. The engine is given a clear
mandate and a time budget, and the runner refuses to open a PR with no
commit.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.agents.acp_adapter import OpenCodeApcAdapter
from dev_org.policy.engine import CREATE_PR, PolicyEngine, Rule
from dev_org.state.models import Attempt, Task

if TYPE_CHECKING:
    import pathlib

#: How long the engine may work before the runner gives up.
ENGINE_BUDGET_S = 15 * 60
#: How often the runner checks whether the engine made a commit.
POLL_EVERY_S = 5


@runtime_checkable
class DeliveryGateway(Protocol):
    """What the runner needs from the gateway: read an issue, open one PR."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Read one issue's fields."""
        ...

    def open_pr(self, *, actor: str, task_id: str, branch: str, title: str, body: str) -> str:
        """Open one PR, idempotently, and return its number."""
        ...


@runtime_checkable
class EngineAdapter(Protocol):
    """What the runner needs from an engine: start one attempt in a workspace."""

    def start_work(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> None:
        """Start one attempt; a repeated start must not create a second owner."""
        ...


class DeliveryError(RuntimeError):
    """The delivery did not complete; the message says where it stopped."""


class DeliveryRunner:
    """Run one issue through a real engine to a real PR."""

    def __init__(
        self,
        *,
        workspace: pathlib.Path,
        gateway: DeliveryGateway,
        engine: EngineAdapter | None = None,
        engine_budget_s: int = ENGINE_BUDGET_S,
    ) -> None:
        """Bind the runner to the workspace, gateway, and engine."""
        self.workspace = workspace
        self.gateway = gateway
        self.engine = engine or OpenCodeApcAdapter()
        self.engine_budget_s = engine_budget_s

    # -- the delivery ------------------------------------------------------

    def deliver(self, *, external_id: str) -> dict[str, object]:
        """Deliver one issue: read it, run the engine, open the PR.

        Returns a summary: the task, the branch, the PR number, and the
        commit the engine made. Raises DeliveryError when the engine made
        no commit within the budget (nothing is opened then).
        """
        issue = self.gateway.read_issue(external_id)
        title = str(issue.get("title") or external_id)
        task = Task(
            id=f"t-{external_id}",
            organization_id="o-1",
            project_id="p-1",
            external_id=external_id,
            title=title,
            priority="P2",
        )
        attempt = Attempt(id=f"a-{task.id}", task_id=task.id)

        branch = self._branch_for(task)
        self._task_id = task.id
        self._ensure_clean_workspace(branch)
        self._run_engine(task=task, attempt=attempt, mandate=str(issue.get("body") or ""))
        commit = self._wait_for_commit(base_branch="main")
        # Main may have moved while the engine worked; dev-org rebases its own
        # branch before opening the PR, so the delivery is never left BEHIND.
        # A conflict is documented, not force-resolved.
        self._rebase_onto_main(branch=branch)
        self._push(branch=branch)
        pr_number = self.gateway.open_pr(
            actor="worker-1",
            task_id=task.id,
            branch=branch,
            title=f"{title} (delivered by dev-org)",
            body=(
                f"Closes {external_id}\n\nDelivered end to end by dev-org: real engine, real commit, real CI."
            ),
        )
        return {
            "task_id": task.id,
            "external_id": external_id,
            "branch": branch,
            "commit": commit,
            "pr": pr_number,
        }

    # -- engine ------------------------------------------------------------

    def _run_engine(self, *, task: Task, attempt: Attempt, mandate: str) -> None:
        """Start the engine in the workspace with a clear mandate and budget."""
        self.engine.start_work(
            task=task,
            attempt=attempt,
            mandate=mandate or "Improve the documentation of this repository.",
            budget=f"{self.engine_budget_s}s",
            workspace=str(self.workspace),
        )

    def _wait_for_commit(self, *, base_branch: str) -> str:
        """Wait for the engine's work, then commit it on the working branch.

        Two ways the engine signals done: it makes a commit itself (HEAD
        moves), or it leaves changes in the working tree without committing
        (the usual OpenCode-over-ACP behaviour — it writes, a human commits).
        The runner accepts both: when the working tree has changes, it
        commits them as the engine's delivery. If neither happens within the
        budget, nothing is opened.
        """
        base_sha = self._git("rev-parse", base_branch).strip()
        deadline = time.monotonic() + self.engine_budget_s
        while time.monotonic() < deadline:
            head = self._git("rev-parse", "HEAD").strip()
            if head != base_sha:
                return head  # the engine committed on its own
            if self._working_tree_changed():
                message = f"delivering issue {self._task_id or ''}"
                self._git("add", "-A")
                self._git("commit", "-m", f"feat: deliver {self._task_id or 'the issue'}")
                return self._git("rev-parse", "HEAD").strip()
            time.sleep(POLL_EVERY_S)
        message = f"engine made no change in {self.engine_budget_s // 60} minutes; nothing opened"
        raise DeliveryError(message)

    def _working_tree_changed(self) -> bool:
        """Whether the working tree differs from HEAD (the engine wrote files)."""
        status = self._git("status", "--porcelain")
        return bool(status.strip())

    _task_id: str | None = None  # set by deliver; used in the commit message

    # -- git plumbing ------------------------------------------------------

    def _ensure_clean_workspace(self, branch: str) -> None:
        """Create and check out a working branch from main in the workspace."""
        if not self.workspace.exists():
            message = f"workspace {self.workspace} does not exist"
            raise DeliveryError(message)
        self._git("checkout", "main")
        # Fetch origin only when it exists (a local test repo has none).
        if self._git("remote").strip():
            self._git("fetch", "origin")
        # A repeat delivery reuses the branch; a first delivery creates it.
        existing = self._git("branch", "--list", branch).strip()
        if existing:
            self._git("checkout", branch)
        else:
            self._git("checkout", "-b", branch)

    def _rebase_onto_main(self, *, branch: str) -> None:
        """Rebase the working branch on the latest main before opening the PR.

        dev-org owns this coordination: it fetches main, checks whether the
        branch is behind, and rebases it when it is, so the delivery is not
        left BEHIND for someone to fix later. A rebase conflict is a
        documented blockage, never force-resolved: the engine's work must
        not be silently rewritten.
        """
        if not self._git("remote").strip():
            return  # a local working copy (a test) has no main to move under it
        self._git("fetch", "origin")
        # merge-base --is-ancestor exits 0 when already up to date (no rebase
        # needed) and 1 when the branch is behind main.
        ancestor = subprocess.run(  # noqa: S603 - git with our own arguments
            [self._git_bin(), "merge-base", "--is-ancestor", "origin/main", "HEAD"],
            cwd=self.workspace,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if ancestor.returncode == 0:
            return  # already up to date; nothing to rebase
        done = subprocess.run(  # noqa: S603 - git with our own arguments
            [self._git_bin(), "rebase", "origin/main"],
            cwd=self.workspace,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if done.returncode != 0:
            self._git("rebase", "--abort")
            detail = done.stderr.strip()[-200:]
            message = f"rebase of {branch} onto main conflicted; documented, not force-resolved: {detail}"
            raise DeliveryError(message)

    def _push(self, *, branch: str) -> None:
        """Push the branch to origin so the PR has a head.

        A local working copy with no remote (a test) skips the push: the
        git double records the PR by branch alone.
        """
        if not self._git("remote").strip():
            return
        self._git("push", "-u", "origin", branch)

    def _git(self, *args: str) -> str:
        """Run git in the workspace; stdout, or an error on failure."""
        git_bin = self._git_bin()
        done = subprocess.run(  # noqa: S603 - git with our own arguments
            [git_bin, *args], cwd=self.workspace, capture_output=True, text=True, timeout=60, check=False
        )
        if done.returncode != 0:
            message = f"git {' '.join(args)} failed: {done.stderr.strip()[-200:]}"
            raise DeliveryError(message)
        return done.stdout

    @staticmethod
    def _git_bin() -> str:
        """The git executable's absolute path (S607: no partial path)."""
        found = shutil.which("git")
        if not found:
            message = "git is not installed"
            raise DeliveryError(message)
        return found

    @staticmethod
    def _branch_for(task: Task) -> str:
        """One branch per delivery, from the task's stable ID."""
        return f"devorg-{task.id}-fix"


def make_policy() -> PolicyEngine:
    """A policy that lets a worker open a PR (the delivery's mandate)."""
    reason = "opening a PR is in the mandate"
    return PolicyEngine(
        version="1.0",
        rules=[Rule(CREATE_PR, "allow", roles=frozenset({"worker"}), reason=reason)],
    )


__all__ = ["DeliveryError", "DeliveryGateway", "DeliveryRunner", "EngineAdapter", "make_policy"]
