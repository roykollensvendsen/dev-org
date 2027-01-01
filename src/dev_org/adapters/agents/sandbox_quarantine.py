"""Take a commit back from a sandbox without trusting it (issue #347).

A sandboxed engine hands the hub a git bundle. Nothing in it is trusted:
it is fetched into a quarantine ref, never onto a branch, and refused when
it is too large, does not grow from the base the hub sent, carries a
submodule, or holds a symbolic link that points out of the tree. Every git
command here runs with hooks switched off, so a hook the bundle carries in
its tree never runs on the hub.
"""

from __future__ import annotations

import posixpath
import shutil
import subprocess
from typing import TYPE_CHECKING

from dev_org.model.contracts.adapter_contracts.engine import EngineError

if TYPE_CHECKING:
    from pathlib import Path

#: The largest bundle the hub takes back, in bytes.
MAX_BUNDLE_BYTES = 50 * 1024 * 1024

_SUBMODULE_MODE = "160000"
_LINK_MODE = "120000"

#: How git is started; the argv is fixed here and never runs through a shell.
_RUN = subprocess.run


class QuarantineRefusedError(EngineError):
    """The returned bundle broke one quarantine rule; nothing reached a branch."""


def git(workspace: Path, *args: str) -> str:
    """Run git in ``workspace`` with hooks off; a failure is an ``EngineError``."""
    exe = shutil.which("git") or "git"
    done = _RUN(
        [exe, "-C", str(workspace), "-c", "core.hooksPath=/dev/null", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        msg = f"git {args[0]} failed: {done.stderr.strip()[-300:]}"
        raise EngineError(msg)
    return done.stdout.strip()


def _link_leaves_tree(path: str, target: str) -> bool:
    """Whether a link at ``path`` pointing at ``target`` reaches outside the tree."""
    if posixpath.isabs(target):
        return True
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
    return joined == ".." or joined.startswith("../")


def _check_tree(workspace: Path, ref: str) -> None:
    """Refuse a submodule or a link out of the tree anywhere in ``ref``."""
    for line in git(workspace, "ls-tree", "-r", "--full-tree", ref).splitlines():
        meta, _, path = line.partition("\t")
        mode, _, sha = meta.split(" ")
        if mode == _SUBMODULE_MODE:
            msg = f"the returned tree carries a submodule at {path}"
            raise QuarantineRefusedError(msg)
        if mode == _LINK_MODE and _link_leaves_tree(path, git(workspace, "cat-file", "blob", sha)):
            msg = f"the returned tree has a link out of the tree at {path}"
            raise QuarantineRefusedError(msg)


def take_bundle(workspace: Path, bundle: Path, *, base: str, quarantine: str) -> str:
    """Fetch ``bundle`` into ``quarantine``, check it, and return its commit.

    The commit must descend from ``base`` and add at least one commit. On a
    refusal the quarantine ref is removed again.
    """
    size = bundle.stat().st_size
    if size > MAX_BUNDLE_BYTES:
        msg = f"the returned bundle is {size} bytes, over the {MAX_BUNDLE_BYTES} limit"
        raise QuarantineRefusedError(msg)
    git(workspace, "fetch", "--quiet", "--no-tags", str(bundle), f"+HEAD:{quarantine}")
    try:
        commit = git(workspace, "rev-parse", f"{quarantine}^{{commit}}")
        _check_base(workspace, base=base, commit=commit)
        _check_tree(workspace, commit)
    except EngineError:
        git(workspace, "update-ref", "-d", quarantine)
        raise
    return commit


def _check_base(workspace: Path, *, base: str, commit: str) -> None:
    """Refuse a commit that does not grow from ``base``."""
    if commit == base:
        msg = "the returned bundle adds no commit"
        raise QuarantineRefusedError(msg)
    try:
        shared = git(workspace, "merge-base", base, commit)
    except EngineError:
        shared = ""  # unrelated histories share no commit
    if shared != base:
        msg = f"the returned commit does not grow from the base {base[:12]}"
        raise QuarantineRefusedError(msg)


__all__ = ["MAX_BUNDLE_BYTES", "QuarantineRefusedError", "git", "take_bundle"]
