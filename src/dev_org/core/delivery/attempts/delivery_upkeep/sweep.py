"""Workspaces of closed issues are removed, so the disk holds (issue #1788).

On 19 December the work folder held 318 delivery worktrees (27 GB), 313 of
them for closed issues. The prune of issue #1225 was written but never called
from the loop, and it kept every workspace without a merged pull request.
One example is ``1011-any-open-pr-holds-issue``: issue #1011 closed on
15 December when PR #1012 merged, its worktree was clean with nothing
unpushed, and it still held 45 MB on 19 December.

:class:`WorkspaceSweep` removes the worktree of a closed issue that no running
delivery holds. Loose work (an uncommitted change or a commit no remote
branch has) is first kept under a ``partial/GH-N/<time>`` tag in the shared
repository, so removal never loses it. :meth:`WorkspaceSweep.remove_issue`
serves one issue as it closes; :meth:`WorkspaceSweep.sweep` walks the whole
folder once a night and reports the count and the bytes freed as
``work.swept``.

The module knows only plain callables: a git runner, whether an issue is
closed and whether a delivery runs for it; the caller wires them (ADR-DEV-012).

It sits outside the delivery package (issue #5306) so the loop's door can
reach the sweep without reaching everything the runner reaches.
"""

from __future__ import annotations

import contextlib
import functools
import os
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from dev_org.core.board.loop import keep
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Iterator
    from datetime import datetime

    #: Runs one git command in a folder; returns its exit code and stdout.
    type Git = Callable[[pathlib.Path, tuple[str, ...]], tuple[int, str]]

#: The trace event one night's sweep writes.
SWEPT_EVENT: Final = "work.swept"
#: The trace event one removed worktree writes.
REMOVED_EVENT: Final = "workspace.removed"
#: The trace event a worktree writes when its loose work could not be kept.
KEEP_FAILED_EVENT: Final = "work.keep_failed"
#: The trace event a workspace with a broken ``.git`` link writes when moved aside (issue #1865).
MOVED_ASIDE_EVENT: Final = "workspace.moved_aside"
_BROKEN_LINK: Final = "its .git file points at a worktree record git no longer has"

#: How many names one keep tries before it lets ``git tag`` report the clash.
_TAG_TRIES: Final = 100

_IDENTITY: Final = ("-c", "user.name=dev-org", "-c", "user.email=dev-org@localhost")


def issue_of(folder: pathlib.Path) -> str | None:
    """The issue number a workspace folder ``<n>-<slug>`` is for, or None."""
    head = folder.name.split("-", 1)[0]
    return head if head.isdigit() else None


class KeepFailedError(RuntimeError):
    """The loose work of a workspace could not be committed or tagged."""

    def __init__(self, step: str, folder: pathlib.Path) -> None:
        """Name the git step that failed and the folder it ran in."""
        super().__init__(f"git {step} failed in {folder}")


def keep_loose_work(git: Git, folder: pathlib.Path, issue: str, now: datetime) -> str | None:
    """Tag the workspace's loose work as ``partial/GH-N/<time>``; return the tag.

    None means there was nothing to keep. A commit or tag that fails raises
    :class:`KeepFailedError`, so the caller never removes work it did not keep.
    """
    dirty = bool(_must(git, folder, ("status", "--porcelain")).strip())
    if dirty:
        _must(git, folder, ("add", "-A"))
        _must(
            git,
            folder,
            (*_IDENTITY, "commit", "-q", "--no-verify", "-m", f"wip: loose work of issue #{issue}"),
        )
    code, ahead = git(folder, ("rev-list", "--count", "HEAD", "--not", "--remotes"))
    if not dirty and code == 0 and ahead.strip() == "0":
        return None
    tag = _free_tag(git, folder, f"partial/GH-{issue}/{now.strftime('%Y%m%dT%H%M%SZ')}")
    _must(git, folder, ("tag", tag, "HEAD"))
    return tag


def _free_tag(git: Git, folder: pathlib.Path, base: str) -> str:
    """The first of ``base``, ``base-2``, ``base-3``... no tag holds yet.

    One round reads the clock once, so two worktrees of the same issue swept in
    that round get the same moment; the repository is shared, so the second
    plain name is already taken (issue #1668's two worktrees, 20 Dec).
    """
    for n in range(1, _TAG_TRIES + 1):
        name = base if n == 1 else f"{base}-{n}"
        if git(folder, ("rev-parse", "-q", "--verify", f"refs/tags/{name}"))[0] != 0:
            return name
    return base  # every try was taken: let git tag fail and report it


def _must(git: Git, folder: pathlib.Path, args: tuple[str, ...]) -> str:
    """Run one git step of keeping; raise :class:`KeepFailedError` when it fails."""
    code, out = git(folder, args)
    if code != 0:
        raise KeepFailedError(" ".join(a for a in args if not a.startswith(("-", "user."))), folder)
    return out


def broken_link(folder: pathlib.Path) -> bool:
    """Whether the folder's ``.git`` file names a worktree record that is gone.

    Git answers such a folder with "gitfile does not point to a valid
    repository", so no git step can ever keep its work (issue #1865).
    """
    try:
        text = (folder / ".git").read_text(encoding="utf-8").strip()
    except OSError:
        return False
    if not text.startswith("gitdir:"):
        return False
    record = folder / text.removeprefix("gitdir:").strip()
    return not (record / "HEAD").is_file()


def _mark(folder: pathlib.Path) -> tuple[int, int]:
    """What a change to the workspace would move: its own and its ``.git`` file's times."""
    try:
        return folder.stat().st_mtime_ns, (folder / ".git").stat().st_mtime_ns
    except OSError:
        return 0, 0


@dataclass(frozen=True)
class SweepPorts:
    """The caller's plain answers: git, whether an issue is closed or running, the sink and the clock.

    ``tried`` is the caller's memory of workspaces whose keep step failed, kept
    across rounds so the same failure is not tried again until the folder
    changes; ``state_root`` is where a broken workspace is moved aside to.
    """

    git: Git
    closed: Callable[[str], bool]
    running: Callable[[str], bool]
    emit: Callable[[str, dict[str, object]], None]
    now: Callable[[], datetime]
    tried: dict[str, tuple[int, int]] = field(default_factory=dict)
    state_root: pathlib.Path | None = None


class WorkspaceSweep:
    """Remove the worktrees of closed issues, keeping their loose work under a tag."""

    def __init__(self, work_root: pathlib.Path, ports: SweepPorts) -> None:
        """Bind the sweep to a work folder and the caller's ports."""
        self.work_root = work_root
        self._git = ports.git
        self._closed = ports.closed
        self._running = ports.running
        self._emit = ports.emit
        self._now = ports.now
        self._tried = ports.tried
        self._state_root = ports.state_root

    def _workspaces(self) -> list[pathlib.Path]:
        if not self.work_root.is_dir():
            return []
        return [f for f in sorted(self.work_root.iterdir()) if (f / ".git").is_file() and issue_of(f)]

    def _failed(self, folder: pathlib.Path, issue: str, reason: str) -> None:
        """Write one ``work.keep_failed`` and remember the folder as it stands now."""
        self._tried[str(folder)] = _mark(folder)
        self._emit(KEEP_FAILED_EVENT, {"issue": issue, "workspace": str(folder), "reason": reason})

    def _move_aside(self, folder: pathlib.Path, issue: str) -> int | None:
        """Move a workspace with a broken ``.git`` link into the kept folder, never deleting it."""
        freed = forms.dir_size(folder)
        try:
            aside = keep.set_aside(folder, self._state_root or forms.state_dir(), self._now())
        except OSError as error:
            self._failed(folder, issue, f"moving aside failed: {error}")
            return None
        self._emit(
            MOVED_ASIDE_EVENT,
            {
                "issue": issue,
                "workspace": str(folder),
                "to": str(aside.kept),
                "reason": _BROKEN_LINK,
                **keep.left_out_fields(aside.left_out),
                "freed_bytes": freed,
            },
        )
        return freed

    def _remove(self, folder: pathlib.Path, issue: str) -> int | None:
        """Remove one worktree after keeping its loose work; return the bytes freed."""
        if self._running(issue) or self._tried.get(str(folder)) == _mark(folder):
            return None
        if broken_link(folder):
            return self._move_aside(folder, issue)
        try:
            tag = keep_loose_work(self._git, folder, issue, self._now())
        except KeepFailedError as error:
            self._failed(folder, issue, str(error))
            return None
        freed = forms.dir_size(folder)
        if self._git(folder, ("worktree", "remove", "--force", str(folder)))[0] != 0:
            return None
        self._emit(
            REMOVED_EVENT, {"issue": issue, "workspace": str(folder), "freed_bytes": freed, "kept_tag": tag}
        )
        return freed

    def remove_issue(self, issue: str) -> int:
        """Remove the worktrees of one closed issue; return how many went."""
        removed = 0
        for folder in self._workspaces():
            if issue_of(folder) == issue and self._remove(folder, issue) is not None:
                removed += 1
        return removed

    def sweep(self) -> tuple[int, int]:
        """Remove every closed issue's worktree; emit ``work.swept``; return count and bytes."""
        count = freed = 0
        for folder in self._workspaces():
            issue = issue_of(folder) or ""
            if not self._closed(issue):
                continue
            got = self._remove(folder, issue)
            if got is not None:
                count += 1
                freed += got
        self._emit(SWEPT_EVENT, {"removed": count, "freed_bytes": freed, "work_root": str(self.work_root)})
        return count, freed


#: The trace event the sweep of attempts' ``TMPDIR`` folders writes (issue #1803).
TMP_SWEPT_EVENT: Final = "tmp.swept"
_TMP_OWNER: Final = ".owner"
#: The ``tmp/<attempt>`` folders of attempts running in this process.
_LIVE_TMP: set[str] = set()


def attempt_tmp_path(attempt: str, root: pathlib.Path | None = None) -> pathlib.Path:
    """The ``TMPDIR`` folder of one attempt, under the state folder's ``tmp/``."""
    base = root if root is not None else forms.attempt_tmp_dir()
    return base / attempt


@contextlib.contextmanager
def attempt_tmp(attempt: str, root: pathlib.Path | None = None) -> Iterator[pathlib.Path]:
    """Make the attempt's ``tmp/<attempt>`` folder, and remove it however the attempt ends."""
    base = root if root is not None else forms.attempt_tmp_dir()
    folder = base / attempt
    folder.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        (folder / _TMP_OWNER).write_text(str(os.getpid()), encoding="utf-8")
    _LIVE_TMP.add(str(folder))
    try:
        yield folder
    finally:
        _LIVE_TMP.discard(str(folder))
        forms.remove_folder_bounded(folder, base)


def with_attempt_tmp[**P, R](run: Callable[P, R]) -> Callable[P, R]:
    """Run a delivery entry inside its attempt's ``tmp/<external_id>`` folder."""

    @functools.wraps(run)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
        with attempt_tmp(str(kwargs.get("external_id") or "attempt")):
            return run(*args, **kwargs)

    return wrapped


def _tmp_running(folder: pathlib.Path) -> bool:
    """Whether the attempt that owns ``folder`` still runs; unsure counts as running."""
    if str(folder) in _LIVE_TMP:
        return True
    try:
        owner = int((folder / _TMP_OWNER).read_text(encoding="utf-8").strip())
    except OSError, ValueError:
        return False
    if owner == os.getpid():
        return False
    try:
        os.kill(owner, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def sweep_attempt_tmp(
    emit: Callable[[str, dict[str, object]], None], root: pathlib.Path | None = None
) -> tuple[int, int]:
    """Remove ``tmp/<attempt>`` folders of attempts no longer running; emit ``tmp.swept``.

    Only the state folder's ``tmp/`` is walked, so nothing in ``/tmp`` is ever touched.
    """
    base = root if root is not None else forms.attempt_tmp_dir()
    count = freed = 0
    folders = sorted(base.iterdir()) if base.is_dir() else []
    for folder in folders:
        if not folder.is_dir() or _tmp_running(folder):
            continue
        size = forms.dir_size(folder)
        forms.remove_folder_bounded(folder, base)
        count += 1
        freed += size
    emit(TMP_SWEPT_EVENT, {"removed": count, "freed_bytes": freed, "tmp_root": str(base)})
    return count, freed


__all__ = [
    "KEEP_FAILED_EVENT",
    "MOVED_ASIDE_EVENT",
    "REMOVED_EVENT",
    "SWEPT_EVENT",
    "TMP_SWEPT_EVENT",
    "KeepFailedError",
    "SweepPorts",
    "WorkspaceSweep",
    "attempt_tmp",
    "attempt_tmp_path",
    "broken_link",
    "issue_of",
    "keep_loose_work",
    "sweep_attempt_tmp",
    "with_attempt_tmp",
]
