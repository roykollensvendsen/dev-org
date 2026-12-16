"""Take a git bundle back from a sandbox without trusting it (issue #347).

A sealed-off room hands back its work as a git bundle. Nothing in it is
trusted: it is fetched into a quarantine ref, never a branch, and refused
when its commit does not grow from the base the hub sent, when it holds a
submodule, when it holds a link that points out of the tree, or when it is
larger than the limit. Every git command here runs with hooks pointed at an
empty place, so a hook the returned tree carries never runs on the hub.
"""

from __future__ import annotations

import posixpath
import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

#: The largest bundle the hub takes back, in bytes.
MAX_BUNDLE_BYTES = 50 * 1024 * 1024

#: Where a returned bundle's commit is kept until it has passed every rule.
QUARANTINE_PREFIX = "refs/quarantine/"

#: Every git call on the hub runs with these, so no hook of any tree runs.
NO_HOOKS = ("-c", "core.hooksPath=/dev/null")

_SUBMODULE_MODE = "160000"
_LINK_MODE = "120000"


class QuarantineRefused(Exception):  # noqa: N818 - named for what it says
    """A returned bundle broke one of the quarantine rules."""


def git(repo: Path, *args: str, timeout_s: int = 300) -> str:
    """Run git in ``repo`` with hooks switched off; return its output."""
    done = subprocess.run(  # noqa: S603 - fixed git argv, no shell
        ["git", *NO_HOOKS, "-C", str(repo), *args],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=False,
    )
    if done.returncode != 0:
        msg = f"git {args[0]} failed: {done.stderr.strip()[-400:]}"
        raise QuarantineRefused(msg)
    return done.stdout


def take_back(repo: Path, bundle: Path, *, base: str, name: str, max_bytes: int = MAX_BUNDLE_BYTES) -> str:
    """Fetch ``bundle`` into a quarantine ref, check it, and return its commit."""
    size = bundle.stat().st_size
    if size > max_bytes:
        msg = f"returned bundle is {size} bytes, over the {max_bytes} limit"
        raise QuarantineRefused(msg)
    ref = f"{QUARANTINE_PREFIX}{name}"
    git(repo, "fetch", "--no-tags", "--no-recurse-submodules", str(bundle), f"+HEAD:{ref}")
    commit = git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}").strip()
    if subprocess.run(  # noqa: S603 - fixed git argv, no shell
        ["git", *NO_HOOKS, "-C", str(repo), "merge-base", "--is-ancestor", base, commit],  # noqa: S607
        capture_output=True,
        check=False,
    ).returncode:
        msg = f"returned commit {commit[:12]} does not grow from base {base[:12]}"
        raise QuarantineRefused(msg)
    _check_tree(repo, commit)
    return commit


def _check_tree(repo: Path, commit: str) -> None:
    """Refuse a submodule or a link that leaves the tree."""
    for line in git(repo, "ls-tree", "-r", "-z", commit).split("\0"):
        if not line:
            continue
        meta, path = line.split("\t", 1)
        mode, _kind, blob = meta.split()
        if mode == _SUBMODULE_MODE or path == ".gitmodules":
            msg = f"returned tree holds a submodule at {path}"
            raise QuarantineRefused(msg)
        if mode == _LINK_MODE:
            target = git(repo, "cat-file", "blob", blob)
            joined = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
            if target.startswith("/") or joined == ".." or joined.startswith("../"):
                msg = f"returned link {path} points out of the tree"
                raise QuarantineRefused(msg)


__all__ = ["MAX_BUNDLE_BYTES", "NO_HOOKS", "QUARANTINE_PREFIX", "QuarantineRefused", "git", "take_back"]
