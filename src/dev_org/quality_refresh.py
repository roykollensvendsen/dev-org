"""Measure main's newest commit once after each merge, in the background (issue #1791).

A full quality measurement of dev-org takes about 40 seconds, so the Quality
tab must never measure while a person presses keys. The loop's merge step is
wrapped by :func:`after_each_merge`: when main has moved since the last pass,
one child process fetches main into the shared checkout, checks the newest
commit out in a working copy of its own, and keeps that commit's document in
the state folder. At most one child runs at a time: the loop never starts a
second while the first lives, and the child holds a lock file besides.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import multiprocessing
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from dev_org import gh_auth
from dev_org.commands import workspace_round
from dev_org.commands.quality import documents_of, kept_or_measured, record_in_history
from dev_org.core.delivery_door import default_workspace
from dev_org.core.merge import MergeStateStore
from dev_org.core.quality import ci_coverage
from dev_org.core.quality import measure as quality
from dev_org.core.quality import profile as quality_profile
from dev_org.core.runner import _git as runner_git
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable

    #: Reads CI's kept coverage figures of one commit, or None when there are none yet.
    FetchFigures = Callable[[Path, str], dict[str, Any] | None]
    #: The loop's event sink: an event type and its payload.
    Sink = Callable[[str, dict[str, object]], None]

#: The ref measured: the remote's main branch as fetched into the shared checkout.
MAIN_REF = "origin/main"
#: The lock file a measuring child holds, so two never run at once.
LOCK_FILE = "quality-refresh.lock"


class Child(Protocol):
    """A started measurement: it only has to say whether it still runs."""

    def is_alive(self) -> bool:
        """Whether the measurement still runs."""
        ...


class Refresher:
    """Starts one measuring child when main has moved; never two at once."""

    def __init__(self, workspace: Path, main_sha: Callable[[], str], spawn: Callable[[Path], Child]) -> None:
        """Bind the shared checkout, the reader of main's last seen commit, and the child starter."""
        self.workspace = workspace
        self.main_sha = main_sha
        self.spawn = spawn
        self.seen = ""
        self.child: Child | None = None

    def running(self) -> bool:
        """Whether the last started child is still measuring."""
        return self.child is not None and self.child.is_alive()

    def maybe_start(self) -> bool:
        """Start a child when main moved since the last start and none runs; True when one started."""
        if not (self.workspace / ".git").exists():
            return False
        sha = self.main_sha()
        if not sha or sha == self.seen or self.running():
            return False
        self.seen = sha
        kept = quality.kept_document(documents_of(self.workspace), sha)
        if kept is not None:
            record_in_history(self.workspace, kept)
            return False
        self.child = self.spawn(self.workspace)
        return True


def after_each_merge(merge_pass: Callable[[], str], refresher: Refresher) -> Callable[[], str]:
    """``merge_pass`` followed by a background measurement when main moved; its reason unchanged."""

    def _pass() -> str:
        reason = merge_pass()
        # a quality measurement never fails the merge step
        with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
            refresher.maybe_start()
        return reason

    return _pass


def after_merge(merge_pass: Callable[[], str], repo: str, on_event: Sink) -> Callable[[], str]:
    """The loop's merge pass, then closed issues' worktrees swept (issue #1788), then main measured."""
    swept_merge = workspace_round.sweeping(merge_pass, repo, on_event)
    return after_each_merge(swept_merge, loop_refresher(default_workspace()))


def _start_child(workspace: Path) -> Child:
    """A fresh interpreter that measures main, so the loop's threads are never forked."""
    child = multiprocessing.get_context("spawn").Process(target=measure_main, args=(workspace,), daemon=True)
    child.start()
    return child


def _last_main_sha() -> str:
    return MergeStateStore().load().last_main_sha


def loop_refresher(workspace: Path) -> Refresher:
    """The refresher the loop wires: main's commit from the merge state, a child process."""
    return Refresher(workspace, _last_main_sha, _start_child)


def checkout_main(workspace: Path, target: Path) -> Path:
    """Fetch main into ``workspace`` and check its newest commit out at ``target``; ``target``."""
    # an offline fetch measures the main already fetched
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        runner_git(workspace, "fetch", "--quiet", "origin", "main")
    sha = runner_git(workspace, "rev-parse", MAIN_REF).strip()
    if (target / ".git").exists():
        runner_git(target, "checkout", "--quiet", "--force", "--detach", sha)
    else:
        runner_git(workspace, "worktree", "prune")
        runner_git(workspace, "worktree", "add", "--quiet", "--force", "--detach", str(target), sha)
    return target


def _repo_of(workspace: Path) -> str:
    """``owner/name`` of the shared checkout's GitHub origin, or '' when it is not on GitHub."""
    url = runner_git(workspace, "remote", "get-url", "origin").strip().removesuffix(".git")
    _, found, rest = url.partition("github.com")
    return rest.lstrip(":/") if found else ""


def _artifact_run(gh: str, repo: str, commit: str) -> str:
    """The id of the CI run on main that kept coverage figures for ``commit``, or ''."""
    query = (
        f'[.artifacts[] | select(.expired | not) | select(.workflow_run.head_sha == "{commit}")]'
        " | max_by(.created_at) | .workflow_run.id // empty"
    )
    path = f"repos/{repo}/actions/artifacts?name=module-coverage&per_page=100"
    found = gh_auth.run_gh([gh, "api", path, "--jq", query], repo=repo, timeout=60)
    return found.stdout.strip() if found.returncode == 0 else ""


def _download(gh: str, repo: str, run_id: str) -> dict[str, Any] | None:
    with tempfile.TemporaryDirectory() as folder:
        command = [
            gh,
            "run",
            "download",
            run_id,
            "--repo",
            repo,
            "--name",
            "module-coverage",
            "--dir",
            folder,
        ]
        got = gh_auth.run_gh(command, repo=repo, timeout=120)
        figures = Path(folder) / "module-coverage.json"
        if got.returncode != 0 or not figures.exists():
            return None
        return dict(json.loads(figures.read_text(encoding="utf-8")))


def ci_figures(workspace: Path, commit: str) -> dict[str, Any] | None:
    """The per-module coverage CI kept for ``commit`` (issue #2722), or None when it kept none yet."""
    gh = shutil.which("gh") or "gh"
    try:
        repo = _repo_of(workspace)
        run_id = _artifact_run(gh, repo, commit) if repo else ""
        return _download(gh, repo, run_id) if run_id else None
    except OSError, subprocess.SubprocessError, ValueError, RuntimeError:
        return None


def with_ci_coverage(
    workspace: Path, checkout: Path, doc: dict[str, Any], fetch: FetchFigures
) -> dict[str, Any]:
    """``doc`` with CI's coverage filled in and kept again; a document that has it already is left alone."""
    if doc.get("system", {}).get("coverage") is not None or not doc.get("commit"):
        return doc
    ci_coverage.apply(doc, fetch(workspace, doc["commit"]), quality_profile.load(checkout))
    folder = documents_of(checkout)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{doc['commit']}.json").write_text(json.dumps(doc, sort_keys=True), encoding="utf-8")
    return doc


def measure_main(workspace: Path, target: Path | None = None, fetch: FetchFigures | None = None) -> bool:
    """Check main out and keep its document, unless another child holds the lock; True when it ran."""
    target = forms.quality_checkout_dir() if target is None else target
    lock_path = forms.quality_lock_file()
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        checkout = checkout_main(workspace, target)
        # the trend charts read the history, so each refresh appends main's record once
        doc = with_ci_coverage(workspace, checkout, kept_or_measured(checkout), fetch or ci_figures)
        record_in_history(checkout, doc)
        return True
