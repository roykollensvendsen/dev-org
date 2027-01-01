"""Tell whether the checkout dev-org runs from is behind the remote's main branch.

The loop's refuse-at-start guard (t-GH-441), the doctor's program row and the
upgrade command read the running checkout through these probes; the loop's
start line names the version it runs on from the same checkout's HEAD.
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
from typing import TYPE_CHECKING

from dev_org.model.board.checkout_status import CheckoutStatus
from dev_org.service import settings

if TYPE_CHECKING:
    from collections.abc import Callable


def _pin_startup_line() -> str:
    """The version the loop names at start; the settings read the pin (t-GH-852)."""
    return settings.pin_startup_line(checkout_head)


def checkout_head() -> str | None:
    """The short sha of the commit this program runs from, or None outside a checkout."""
    root = _checkout_root()
    return _short_sha(root, "HEAD") if root is not None else None


#: The remote's main branch the loop compares its checkout against (t-GH-441).
_MAIN_REF = "origin/main"


def _checkout_root() -> pathlib.Path | None:
    """The git root of the checkout this program runs from, or None.

    The loop's refuse-at-start guard (t-GH-441) compares the checkout it
    runs from with the remote's main branch, so a stale checkout never
    delivers work under rules it no longer has. The checkout is the one the
    running program lives in: the git root that contains this module.
    """
    git = shutil.which("git")
    if git is None:
        return None
    here = pathlib.Path(__file__).resolve().parent.parent.parent
    done = subprocess.run(  # noqa: S603 - git with our own arguments
        [git, "-C", str(here), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if done.returncode != 0:
        return None
    root = done.stdout.strip()
    return pathlib.Path(root) if root else None


def _git_root(root: pathlib.Path) -> pathlib.Path | None:
    """The git toplevel that contains ``root``, or None when it is not in one.

    ``_checkout_root`` finds the running program's checkout; tests point this
    at a temporary repository to prove the comparison without touching the
    operator's live checkout (DEL-R38).
    """
    git = shutil.which("git")
    if git is None:
        return None
    done = subprocess.run(  # noqa: S603 - git with our own arguments
        [git, "-C", str(root), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if done.returncode != 0:
        return None
    toplevel = done.stdout.strip()
    return pathlib.Path(toplevel) if toplevel else None


def _short_sha(root: pathlib.Path, ref: str) -> str | None:
    """A ref's short sha in the checkout, or None when the ref is absent."""
    git = shutil.which("git")
    if git is None:
        return None
    done = subprocess.run(  # noqa: S603 - git with our own arguments
        [git, "-C", str(root), "rev-parse", "--short", ref],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if done.returncode != 0:
        return None
    return done.stdout.strip() or None


def _is_behind(root: pathlib.Path) -> bool | None:
    """Whether the checkout's HEAD is behind ``origin/main``, or None unknown.

    ``HEAD`` is behind when it is an ancestor of ``origin/main`` and the two
    differ: the remote main branch has commits the checkout does not. A
    checkout that is ahead of, or diverged from, ``origin/main`` is not
    ``behind`` — it has its own commits, which a merge would keep.
    """
    git = shutil.which("git")
    if git is None:
        return None
    probe = subprocess.run(  # noqa: S603 - git with our own arguments
        [git, "-C", str(root), "merge-base", "--is-ancestor", "HEAD", _MAIN_REF],
        capture_output=True,
        check=False,
        timeout=30,
    )
    if probe.returncode not in (0, 1):
        return None
    return probe.returncode == 0


def checkout_staleness(root: pathlib.Path | None = None) -> CheckoutStatus | None:
    """Whether the checkout this program runs from is behind ``origin/main``.

    The refuse-at-start guard's probe (t-GH-441): reads the running
    checkout's HEAD and the remote's main branch and reports whether the
    checkout is behind it. ``root`` is the checkout to compare; when None,
    it is the checkout the running program lives in. ``None`` means the
    comparison cannot be made — no git, no checkout root, or no
    ``origin/main`` to compare — and an incomparable checkout is not refused
    (an installed program has no checkout to be behind; DEL-R35 is a later
    slice). The loop compares once at start, so this probe is cheap and
    read-only.
    """
    base = _git_root(root) if root is not None else _checkout_root()
    if base is None:
        return None
    head = _short_sha(base, "HEAD")
    needed = _short_sha(base, _MAIN_REF)
    if head is None or needed is None:
        return None
    ancestor = _is_behind(base)
    if ancestor is None:
        return None
    # An ancestor that is not the same commit is exactly "behind": the remote
    # main branch has commits this checkout does not.
    return CheckoutStatus(head=head, needed=needed, behind=ancestor and head != needed)


def reading_at_start() -> Callable[[], CheckoutStatus | None]:
    """Read the checkout now, and answer the loop's start guard with this reading.

    The guard asks whether the code this process loaded is behind main. A
    loop can spend minutes on setup before it asks, while the watch holds the
    rig still and any fetch in a checkout sharing the rig's git folder moves
    ``origin/main``; asked that late, the guard refused a loop that was current
    when it started (issue #6178). Read when the process starts, it judges
    the code the process actually runs.
    """
    status = checkout_staleness()
    return lambda: status
