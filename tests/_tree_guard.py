"""The guard that keeps the suite from leaving files in the source tree (t-GH-1122).

A test that wrote a throwaway file under ``tests/`` raced every test that
checks the tree: a nested ``dev-org check`` in another worker saw the file
and failed on its style (main went red on 16 December). The suite records
the files git does not track under ``tests/`` and ``src/`` when it starts,
and fails at the end if any new one appeared.

A pytest started inside a running suite on the same checkout leaves the tree
to the outer suite: the outer suite's other workers keep writing there while
the nested run lasts, so the nested run would fail on a neighbour's file with
every test passed (issue #6321). The outer suite names the checkout it
watches in ``PARENT_ENV``, which every child process inherits.
"""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import MutableMapping
    from pathlib import Path

#: The folders no test may leave a file in.
WATCHED = ("tests", "src")

#: The checkout a running suite already watches, handed down to its children.
PARENT_ENV = "DEVORG_TREE_GUARD_ROOT"


def watch(root: Path, environ: MutableMapping[str, str] = os.environ) -> frozenset[str] | None:
    """Start watching ``root``, or None when a running suite already watches it.

    A suite that watches ``root`` names it in ``environ``, so a pytest it
    starts on the same checkout knows to leave the tree to it, while one on
    another checkout still watches its own.
    """
    here = str(root.resolve())
    if environ.get(PARENT_ENV) == here:
        return None
    environ[PARENT_ENV] = here
    return untracked(root)


def untracked(root: Path) -> frozenset[str] | None:
    """The files git does not track (nor ignore) under the watched folders.

    None when ``root`` is not a git working copy, so a child suite run from a
    temporary folder is not checked.
    """
    try:
        done = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard", "-z", "--", *WATCHED],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if done.returncode != 0:
        return None
    return frozenset(name for name in done.stdout.split("\0") if name)


def left_behind(before: frozenset[str] | None, root: Path) -> list[str]:
    """The untracked files under the watched folders that appeared since ``before``."""
    if before is None:
        return []
    after = untracked(root)
    if after is None:
        return []
    return sorted(after - before)


def complaint(files: list[str]) -> str:
    """The message that fails the suite, naming every file left behind."""
    return (
        "the suite left files in the source tree that git does not track; a test must "
        "write into its own temporary folder, because a nested check walks the tree "
        "(t-GH-1122): " + ", ".join(files)
    )
