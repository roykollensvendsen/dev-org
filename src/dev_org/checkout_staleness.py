"""Tell whether the checkout dev-org runs from is behind the remote's main branch.

The loop's refuse-at-start guard (t-GH-441), the doctor's program row and the
upgrade command read the running checkout through these probes; the loop's
start line names the version it runs on from the same checkout's HEAD.
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess

from dev_org import settings
from dev_org.core.checkout_status import CheckoutStatus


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
    here = pathlib.Path(__file__).resolve().parent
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
    out = _git_out(root, "rev-parse", "--short", ref)
    if out is None:
        return None
    return out.strip() or None


def _git_out(root: pathlib.Path, *args: str) -> str | None:
    """What one read-only git command prints in ``root``, or None when it fails."""
    git = shutil.which("git")
    if git is None:
        return None
    done = subprocess.run(  # noqa: S603 - git with our own arguments
        [git, "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    return done.stdout if done.returncode == 0 else None


def merged_since(root: pathlib.Path, old: str, new: str) -> tuple[list[str], list[str]] | None:
    """The paths and commit messages from ``old`` to ``new``, or None when git cannot tell.

    The loop's own code watch hands these to the restart decision (DEL-R58),
    so only a change the running program uses restarts it.
    """
    paths = _git_out(root, "diff", "--name-only", old, new)
    bodies = _git_out(root, "log", "--format=%B%x00", f"{old}..{new}")
    if paths is None or bodies is None:
        return None
    changed = [line.strip() for line in paths.splitlines() if line.strip()]
    return changed, [body.strip() for body in bodies.split("\0") if body.strip()]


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
