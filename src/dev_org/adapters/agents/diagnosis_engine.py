"""A diagnosis session on Claude Code, on the operator's subscription (t-GH-2026).

The failure diagnosis policy (``dev_org.core.delivery.failures.failure_diagnosis``) only knows
the ``DiagnosisEngine`` contract: one ``diagnose(prompt) -> str``. This adapter
fills it by running ``claude -p`` once, so the session can read the code, run
checks and open the pull request or issue it ends on.

The session never runs in the shared checkout every delivery builds its
worktree from (issue #2055): a session that switched branch or left files
there broke every delivery. It gets its own worktree, made from
``origin/main`` under the work folder and removed when it ends. And it holds
a lock file while it runs, so one session runs on the machine at a time,
across every loop.

A session may still add a worktree of its own, to try a hypothesis in a
clean checkout (issue #2123). Every worktree added while it ran that is not
under the deliveries' work folder is removed and pruned when it ends, and
``diagnosis.scratch_removed`` journals the paths.

Nothing a session started may outlive it (issue #5839): the session runs in
a process group of its own, ended on timeout and when it returns, and every
process still working in a worktree is stopped before that worktree goes.

A session that is missing, fails or runs past its time gives an empty answer
rather than raising: the policy then records the diagnosis as ``none``, and
the loop that journaled the failure goes on.
"""

from __future__ import annotations

import contextlib
import fcntl
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.agents.session_processes import finish_in_group, stop_processes_in
from dev_org.foundation.state import forms
from dev_org.foundation.support.git_run import GIT_TIMEOUT_SECONDS, timed_out_as_failure

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

#: The longest one diagnosis session may run before it is cut.
SESSION_TIMEOUT_S = 1800

#: The branch the session's worktree is made from.
BASE = "origin/main"

#: The trace event that names the worktrees a session added and left behind.
SCRATCH_REMOVED = "diagnosis.scratch_removed"


def _git(repo: Path, *args: str) -> str:
    """One Git command in ``repo``; its stdout, or it raises.

    Kept here rather than borrowed from ``dev_org.core.generation.build.runner``: an agents
    adapter may not import the core layer above it (ADR-DEV-012).
    """
    try:
        done = subprocess.run(  # noqa: S603 - git with our own arguments
            ["git", "-C", str(repo), *args],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        raise timed_out_as_failure(error) from error
    return done.stdout


class ClaudeCodeDiagnosis:
    """Run one Claude Code print-mode session per diagnosis, in its own worktree."""

    def __init__(
        self,
        checkout: Path | None = None,
        timeout_s: int = SESSION_TIMEOUT_S,
        *,
        work: Path | None = None,
        lock: Path | None = None,
        on_event: Callable[[str, dict[str, object]], None] | None = None,
    ) -> None:
        """Hold the checkout, where the worktree goes, the lock, the time limit and the journal."""
        self.checkout = checkout
        self.timeout_s = timeout_s
        self.work = work
        self.lock = lock
        self.on_event = on_event

    def diagnose(self, prompt: str) -> str:
        """The session's final text, or an empty string when it gave none."""
        return self.session_apart(prompt)

    def session_apart(self, prompt: str) -> str:
        """Run the session in its own worktree, holding the machine's diagnosis lock."""
        if self.checkout is None:
            return run_session(prompt, None, self.timeout_s)
        lock = self.lock if self.lock is not None else forms.diagnosis_lock_file()
        work = self.work if self.work is not None else forms.diagnosis_work_dir()
        deliveries = work.parent  # the deliveries' work folder, which holds the diagnosis folder
        with one_on_the_machine(lock):
            before = worktrees(self.checkout)
            try:
                with own_worktree(self.checkout, work) as tree:
                    return run_session(prompt, tree, self.timeout_s)
            except subprocess.SubprocessError, OSError:
                return ""
            finally:
                self.journal(remove_scratch(self.checkout, before, deliveries))

    def journal(self, removed: list[str]) -> None:
        """Journal the worktrees a session left behind, when there were any."""
        if removed and self.on_event is not None:
            self.on_event(SCRATCH_REMOVED, {"paths": removed})


@contextlib.contextmanager
def one_on_the_machine(path: Path) -> Iterator[None]:
    """Hold the diagnosis lock file; wait while another loop's session holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def own_worktree(checkout: Path, work: Path) -> Iterator[Path]:
    """A detached worktree of ``origin/main`` under ``work``, removed when the block ends."""
    work.mkdir(parents=True, exist_ok=True)
    tree = work / f"session-{uuid.uuid4().hex[:12]}"
    _git(checkout, "fetch", "--quiet", "origin", "main")
    _git(checkout, "worktree", "add", "--quiet", "--detach", str(tree), BASE)
    try:
        yield tree
    finally:
        stop_processes_in(tree)
        with contextlib.suppress(subprocess.SubprocessError, OSError):
            _git(checkout, "worktree", "remove", "--force", str(tree))
        shutil.rmtree(tree, ignore_errors=True)
        with contextlib.suppress(subprocess.SubprocessError, OSError):
            _git(checkout, "worktree", "prune")


def worktrees(checkout: Path) -> set[Path]:
    """The worktrees the shared repository lists; none when it cannot be read."""
    try:
        listing = _git(checkout, "worktree", "list", "--porcelain")
    except subprocess.SubprocessError, OSError:
        return set()
    lines = listing.splitlines()
    return {Path(line.removeprefix("worktree ")) for line in lines if line.startswith("worktree ")}


def remove_scratch(checkout: Path, before: set[Path], deliveries: Path) -> list[str]:
    """Remove and prune each worktree added since ``before`` that is not a delivery's; their paths."""
    added = sorted(tree for tree in worktrees(checkout) - before if not tree.is_relative_to(deliveries))
    for tree in added:
        stop_processes_in(tree)
        with contextlib.suppress(subprocess.SubprocessError, OSError):
            _git(checkout, "worktree", "remove", "--force", str(tree))
        shutil.rmtree(tree, ignore_errors=True)
    if added:
        with contextlib.suppress(subprocess.SubprocessError, OSError):
            _git(checkout, "worktree", "prune")
    return [str(tree) for tree in added]


def run_session(prompt: str, cwd: Path | None, timeout_s: int) -> str:
    """Run ``claude -p`` on the prompt; its output, or an empty string when it gave none."""
    if shutil.which("claude") is None:
        return ""
    try:
        child = subprocess.Popen(
            ["/usr/bin/env", "claude", "-p"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=cwd,
            start_new_session=True,  # its own process group, ended with it (issue #5839)
        )
    except OSError:
        return ""
    result = finish_in_group(child, prompt, timeout_s)
    if result is None or result[0] != 0:
        return ""
    return result[1]
