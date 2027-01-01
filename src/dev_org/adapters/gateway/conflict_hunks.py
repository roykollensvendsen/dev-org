"""Find a pull request's real conflicting hunks by a trial rebase (issue #1498).

The conflict send-back used to carry an empty hunk list, so the engine got no
conflict to resolve. This clones the repository into a scratch folder, never
the rig's own checkout, rebases the branch onto main, and names every
conflicted region where the rebase stops, as ``path:first-last``.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github_dir import _git as _run

if TYPE_CHECKING:
    import subprocess

#: How many rebase steps the trial walks before it stops looking.
_STEP_LIMIT = 200


#: Git settings for the scratch clone: no editor, and no background upkeep, so
#: nothing writes into the folder while it is removed (issue #1616).
QUIET_GIT = (
    "-c",
    "core.editor=true",
    "-c",
    "gc.auto=0",
    "-c",
    "maintenance.auto=false",
    "-c",
    "fetch.writeCommitGraph=false",
    "-c",
    "core.commitGraph=false",
)


def _git(folder: str, *args: str) -> subprocess.CompletedProcess[str]:
    return _run([*QUIET_GIT, "-C", folder, *args], cwd=None)


def marked_regions(text: str) -> list[tuple[int, int]]:
    """The 1-based line ranges of the conflict markers in ``text``."""
    regions: list[tuple[int, int]] = []
    start = 0
    for number, line in enumerate(text.splitlines(), start=1):
        if line.startswith("<<<<<<< "):
            start = number
        elif line.startswith(">>>>>>> ") and start:
            regions.append((start, number))
            start = 0
    return regions


def _stopped_hunks(folder: str) -> list[str]:
    names = _git(folder, "diff", "--name-only", "--diff-filter=U").stdout.split()
    hunks: list[str] = []
    for name in names:
        path = Path(folder) / name
        text = path.read_text(errors="replace") if path.is_file() else ""
        regions = marked_regions(text)
        hunks += [f"{name}:{first}-{last}" for first, last in regions] or [name]
    return hunks


def trial_rebase_hunks(remote: str, branch: str, base: str = "main") -> list[str]:
    """The conflicting hunks of ``branch`` rebased onto ``base``, in a scratch clone of ``remote``.

    The clone's removal never raises: a file git writes late must not end the
    merge pass that asked (issue #1616).
    """
    folder = tempfile.mkdtemp(prefix="dev-org-conflict-hunks-")
    try:
        return _hunks_in(folder, remote, branch, base)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _hunks_in(folder: str, remote: str, branch: str, base: str) -> list[str]:
    if _git(folder, "clone", "--quiet", remote, ".").returncode != 0:
        return []
    _git(folder, "config", "user.name", "dev-org")
    _git(folder, "config", "user.email", "dev-org@localhost")
    if _git(folder, "checkout", "--quiet", "-B", branch, f"origin/{branch}").returncode != 0:
        return []
    if _git(folder, "rebase", f"origin/{base}").returncode == 0:
        return []
    hunks: list[str] = []
    for _ in range(_STEP_LIMIT):
        found = _stopped_hunks(folder)
        if not found:
            break
        hunks += found
        # Take the branch's side of this step and walk on, so later steps show their conflicts too.
        _git(folder, "checkout", "--theirs", "--", ".")
        _git(folder, "add", "-A")
        if _git(folder, "rebase", "--continue").returncode == 0:
            break
    _git(folder, "rebase", "--abort")
    return hunks
