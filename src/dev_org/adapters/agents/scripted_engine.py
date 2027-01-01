"""An engine that applies a prepared change in seconds (issue #1346).

A live delivery takes 10 to 20 minutes and spends quota, so the loop's own
steps (pick, branch, checks, PR, CI wait, merge, retry) cannot be exercised
quickly. This engine does no thinking: the test project keeps the finished
change for an issue on a ``solutions/<key>`` branch, and the engine applies
that branch's diff against ``main`` in the workspace, commits it with the
issue's title, and reports what it did.

An issue line ``Solution: <key>`` names the branch, so the change is found
whatever number the issue was filed with; without the line the key is the
issue's number.

An issue line ``Scripted: fail-first`` makes the first attempt leave the
work undone and a later one apply it; ``Scripted: error-first`` makes the
first attempt raise an engine error that reads as a rate limit and a later
one apply it; ``Scripted: never`` makes every attempt raise an engine error
that names no provider fault, so each one counts as failed;
``Scripted: red-first`` makes the first attempt apply ``solutions/<key>-broken``,
a change that passes on the machine and fails in CI, and a later one leave the
files as ``solutions/<key>`` has them; ``Scripted: uncommitted`` makes every
attempt leave the solution's change in the working copy without a commit, as
an engine that forgets to commit does, and dev-org's finishing step, shared
with the ACP adapters, then commits it under its fixed message (GIT-R8,
issue #5250). Which attempts the
engine has already seen for an issue is kept in the repository's shared git
folder, so every worktree of the test project sees the same count.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from dev_org.adapters.agents import engine_finish
from dev_org.model.contracts.adapter_contracts.engine import Capabilities, EngineError

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.foundation.state.models import Attempt, Task

Mode = Literal["apply", "fail-first", "error-first", "never", "red-first", "uncommitted"]
#: The modes a ``Scripted:`` line may name, in the order a refusal lists them.
_LINE_MODES: tuple[Mode, ...] = ("error-first", "fail-first", "never", "red-first", "uncommitted")

_MODE_LINE = re.compile(r"^\s*Scripted:\s*(?P<mode>[a-z-]+)\s*$", re.IGNORECASE | re.MULTILINE)

_ERROR_FIRST_TEXT = "Scripted: error-first: the engine session failed: rate limit reached"
_NEVER_TEXT = "Scripted: never: this issue cannot be delivered, so nothing was changed"
_SOLUTION_LINE = re.compile(r"^[ \t]*Solution:(?P<key>.*)$", re.IGNORECASE | re.MULTILINE)
_SOLUTION_KEY = re.compile(r"[a-z0-9][a-z0-9-]*")
#: Added to a solution branch's name for the change ``red-first`` applies first.
BROKEN_SUFFIX = "-broken"
_IDENTITY = ("-c", "user.name=dev-org scripted engine", "-c", "user.email=scripted@dev-org.invalid")


def scripted_mode(text: str) -> Mode:
    """The mode an issue's ``Scripted:`` line asks for; ``apply`` without one."""
    found = _MODE_LINE.search(text)
    if found is None:
        return "apply"
    named = found.group("mode").lower()
    for mode in _LINE_MODES:
        if mode == named:
            return mode
    msg = f"unknown Scripted mode {named!r}: expected {', '.join(_LINE_MODES[:-1])} or {_LINE_MODES[-1]}"
    raise EngineError(msg)


def issue_number(task: Task) -> str:
    """The issue's number, read from the end of the board id or the task id."""
    for source in (task.external_id or "", task.id):
        found = re.search(r"(\d+)$", source)
        if found:
            return found.group(1)
    msg = f"task {task.id} names no issue number"
    raise EngineError(msg)


def solution_branch(text: str, issue: str) -> str:
    """The branch an issue's ``Solution:`` line names; the one for its number without a line."""
    found = _SOLUTION_LINE.search(text)
    if found is None:
        return f"solutions/{issue}"
    key = found.group("key").strip()
    if _SOLUTION_KEY.fullmatch(key) is None:
        msg = f"bad Solution key {key!r}: expected small letters, digits and hyphens"
        raise EngineError(msg)
    return f"solutions/{key}"


@dataclass(frozen=True)
class ScriptedReport:
    """What the engine did in one delivery."""

    issue: str
    mode: Mode
    applied: bool
    commit: str
    summary: str
    committed: bool = True


def _git(workspace: str, *args: str, stdin: bytes | None = None) -> bytes:
    git = shutil.which("git")
    if git is None:
        msg = "git is not installed"
        raise EngineError(msg)
    done = subprocess.run(  # noqa: S603 - git with our own arguments
        [git, *args],
        cwd=workspace,
        timeout=60,
        input=stdin,
        capture_output=True,
        check=False,
    )
    if done.returncode != 0:
        msg = f"git {' '.join(args)} failed: {done.stderr.decode(errors='replace').strip()}"
        raise EngineError(msg)
    return done.stdout


def _resolve(workspace: str, branch: str) -> str:
    """The commit of ``branch``: local, then the remote's copy, then fetched."""
    for ref in (f"refs/heads/{branch}", f"refs/remotes/origin/{branch}"):
        try:
            return _git(workspace, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").decode().strip()
        except EngineError:
            continue
    try:
        _git(workspace, "fetch", "--quiet", "origin", branch)
        return _git(workspace, "rev-parse", "FETCH_HEAD").decode().strip()
    except EngineError as exc:
        msg = f"the test project has no branch {branch}"
        raise EngineError(msg) from exc


def _apply(workspace: str, branch: str) -> None:
    """Stage the change ``branch`` holds against ``main``."""
    base = _resolve(workspace, "main")
    diff = _git(workspace, "diff", "--binary", f"{base}...{_resolve(workspace, branch)}")
    if not diff.strip():
        msg = f"{branch} holds no change against main"
        raise EngineError(msg)
    _git(workspace, "apply", "--index", "-", stdin=diff)


def _changed(workspace: str, base: str, other: str) -> set[str]:
    return set(_git(workspace, "diff", "--name-only", "-z", base, other).decode().split("\0")) - {""}


def _mend(workspace: str, branch: str) -> None:
    """Stage every file the workspace or ``branch`` changed so it reads as ``branch`` has it."""
    base = _resolve(workspace, "main")
    solution = _resolve(workspace, branch)
    wanted = _changed(workspace, base, solution)
    if not wanted:
        msg = f"{branch} holds no change against main"
        raise EngineError(msg)
    in_solution = set(_git(workspace, "ls-tree", "-r", "-z", "--name-only", solution).decode().split("\0"))
    paths = sorted(wanted | _changed(workspace, base, "HEAD"))
    kept = [path for path in paths if path in in_solution]
    gone = [path for path in paths if path not in in_solution]
    _git(workspace, "checkout", solution, "--", *kept)
    if gone:
        _git(workspace, "rm", "--quiet", "--ignore-unmatch", "-r", "--", *gone)
    if not _git(workspace, "diff", "--cached", "--name-only").strip():
        msg = f"the workspace already holds {branch}"
        raise EngineError(msg)


def _place(workspace: str, branch: str, *, red_first: bool, first: bool) -> str:
    """Stage the solution in the workspace; the branch whose change it now holds.

    A ``red-first`` issue gets the broken change first and the mended files later.
    """
    if not red_first:
        _apply(workspace, branch)
        return branch
    if first:
        _apply(workspace, f"{branch}{BROKEN_SUFFIX}")
        return f"{branch}{BROKEN_SUFFIX}"
    _mend(workspace, branch)
    return branch


class ScriptedEngine:
    """Apply the change stored on the issue's solution branch instead of writing one."""

    engine_name = "scripted"

    def __init__(
        self,
        *,
        event_sink: Callable[[dict[str, object]], None] | None = None,
        memory_dir: Path | None = None,
    ) -> None:
        """Send each report to ``event_sink``; keep seen attempts in ``memory_dir``."""
        self.event_sink = event_sink
        self.memory_dir = memory_dir
        self.report: ScriptedReport | None = None

    def report_capabilities(self) -> Capabilities:
        """The engine only applies a prepared change; it holds no session."""
        return Capabilities(version="1", deliver="supported")

    def session_usage(self) -> object | None:
        """The engine calls no model, so it has no usage to report."""
        return None

    def deliver_issue(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> str:
        """Apply the stored change, leave it undone or fail, as the issue asks; return the head."""
        del budget  # the engine finishes in seconds
        issue = issue_number(task)
        mode = scripted_mode("\n".join([mandate, *task.acceptance_criteria]))
        first = self._note_attempt(workspace, issue, attempt.id)
        if mode == "error-first" and first:
            raise EngineError(_ERROR_FIRST_TEXT)
        if mode == "never":
            raise EngineError(_NEVER_TEXT)
        if mode == "fail-first" and first:
            head = _git(workspace, "rev-parse", "HEAD").decode().strip()
            summary = "Scripted: fail-first leaves the first attempt undone"
            return self._finish(ScriptedReport(issue, mode, applied=False, commit=head, summary=summary))
        solution = solution_branch(mandate, issue)
        branch = _place(workspace, solution, red_first=mode == "red-first", first=first)
        if mode == "uncommitted":
            return self._leave_uncommitted(task, attempt, workspace, branch)
        _git(workspace, *_IDENTITY, "commit", "--quiet", "-m", task.title)
        head = _git(workspace, "rev-parse", "HEAD").decode().strip()
        summary = f"applied {branch} as {head[:12]}"
        return self._finish(ScriptedReport(issue, mode, applied=True, commit=head, summary=summary))

    def _leave_uncommitted(self, task: Task, attempt: Attempt, workspace: str, branch: str) -> str:
        """Report the applied change as left uncommitted, then let dev-org's finishing step commit it."""
        head = _git(workspace, "rev-parse", "HEAD").decode().strip()
        summary = f"Scripted: uncommitted applied {branch} and made no commit"
        left = ScriptedReport(issue_number(task), "uncommitted", applied=True, commit=head, summary=summary)
        self._finish(replace(left, committed=False))

        def git(*args: str) -> str:
            return _git(workspace, *args).decode()

        touched = engine_finish.status_files(git("status", "--porcelain", "--untracked-files=all"))
        done = engine_finish.Finish(task=task, git=git, record_commit=lambda _sha: None, attempt=attempt)
        return engine_finish.finalize(done, base_sha=head, touched=touched)

    def _finish(self, report: ScriptedReport) -> str:
        self.report = report
        if self.event_sink is not None:
            self.event_sink({"type": "scripted.report", **report.__dict__})
        return report.commit

    def _note_attempt(self, workspace: str, issue: str, attempt_id: str) -> bool:
        """Record ``attempt_id`` for ``issue``; whether it is the issue's first attempt."""
        folder = self.memory_dir
        if folder is None:
            common = _git(workspace, "rev-parse", "--git-common-dir").decode().strip()
            folder = (Path(workspace) / common).resolve() / "dev-org-scripted"
        folder.mkdir(parents=True, exist_ok=True)
        record = folder / f"{issue}.json"
        seen: list[str] = json.loads(record.read_text()) if record.exists() else []
        if attempt_id not in seen:
            seen.append(attempt_id)
            record.write_text(json.dumps(seen))
        return seen.index(attempt_id) == 0


__all__ = [
    "BROKEN_SUFFIX",
    "ScriptedEngine",
    "ScriptedReport",
    "issue_number",
    "scripted_mode",
    "solution_branch",
]
