"""A delivery's own temporary folder inside its work folder (issue #3437).

On 23 December the shared ``/tmp``, a 16 GB memory-backed folder, held 45
test runs of 4.0 GB under ``pytest-of-roy``, left by deliveries running side
by side. The Claude Code engine started without ``TMPDIR``, so every test it
ran wrote there. Each delivery now gets ``.devorg/tmp`` in its own work
folder as ``TMPDIR``, and the folder goes when the delivery ends.
"""

from __future__ import annotations

import contextlib
import pathlib
import shutil
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

#: The temporary folder's place under a delivery's work folder; ``.devorg`` is ignored by Git.
TMP_PARTS = (".devorg", "tmp")

#: The variables Python, pytest and the shell read for the temporary folder.
TMP_VARIABLES = ("TMPDIR", "TMP", "TEMP")

#: The folder Git never searches above for a repository, when it starts below it.
GIT_CEILING = "GIT_CEILING_DIRECTORIES"


def delivery_tmp_path(workspace: str | pathlib.Path) -> pathlib.Path:
    """The temporary folder of the delivery working in ``workspace``."""
    return pathlib.Path(workspace).joinpath(*TMP_PARTS)


def with_delivery_tmp(env: dict[str, str], workspace: str | pathlib.Path) -> dict[str, str]:
    """``env`` with every temporary-folder variable on the delivery's own folder, made if missing.

    The folder lies inside the delivery's checkout, so Git stops looking for a
    repository there: a test in a folder that is no repository must not find
    the delivery's own above it, as it never did in ``/tmp``.
    """
    folder = delivery_tmp_path(workspace)
    folder.mkdir(parents=True, exist_ok=True)
    return {**env, **dict.fromkeys(TMP_VARIABLES, str(folder)), GIT_CEILING: str(folder)}


@contextlib.contextmanager
def delivery_tmp(workspace: str | pathlib.Path) -> Iterator[pathlib.Path]:
    """Make the delivery's temporary folder, and remove it however the delivery ends."""
    folder = delivery_tmp_path(workspace)
    folder.mkdir(parents=True, exist_ok=True)
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)
