"""Main as it stands today, for the propagation cost bar of the quality ratchet (issue #5715).

The ratchet measures the merge-base a branch started from. Main may have
fallen since, through decoupling, and the cost bar is the lower of the two;
this helper measures the tip of ``origin/main``, or says why it cannot.
"""

from __future__ import annotations

import subprocess
import warnings
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

#: Said when main's tip cannot be measured, so the cost bar is the merge-base alone.
NO_TIP = "main's tip could not be measured; the propagation cost bar is the merge-base alone"


def tip_of(root: pathlib.Path, measure: Callable[[str], dict[str, Any]]) -> dict[str, Any] | None:
    """``measure`` of the commit at the tip of ``origin/main``; None, with a warning, when there is none."""
    done = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", "origin/main^{commit}"],
        cwd=root,
        capture_output=True,
        check=False,
    )
    commit = done.stdout.decode().strip()
    if done.returncode != 0 or not commit:
        warnings.warn(NO_TIP, stacklevel=2)
        return None
    return measure(commit)
