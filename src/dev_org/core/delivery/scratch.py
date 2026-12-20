"""The delivery's scratch space: measure its disk, warn, pause and clean it.

One job (issue #2169): a delivery attempt writes into a scratch folder under
the work folder, and the loop and ``dev-org doctor`` must know whether that
disk, and /tmp, have room. This file measures the two mounts, says when one
is too full to warn on or to start a delivery, and removes scratch a dead
attempt left. It moved out of the runner's ``__init__.py`` unchanged; the
package re-exports every name, so ``dev_org.core.delivery.clean_scratch``
still works.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import sys

from dev_org.state import forms

#: The marker a delivery attempt's scratch folder carries to say which process
#: owns it (t-GH-823). The loop's start-up clean-up reads it; a scratch folder
#: whose owner is gone is no longer live and may be removed (AC2).
SCRATCH_OWNER_FILE = ".owner"

#: How often the loop's disk gate considers an amount of free space too small
#: to start a delivery (t-GH-823 AC3): below this many bytes the loop pauses
#: with a reason instead of starting work.
SCRATCH_MIN_FREE_BYTES = 2 * 1024 * 1024 * 1024

#: The fraction of a mount that is "too full" for ``dev-org doctor`` to warn
#: on (t-GH-823 AC3): above 80 % the work folder's or /tmp's row reads a note.
SCRATCH_WARN_FRACTION = 0.8

#: The system's temporary folder, the second mount the disk rules compare.
_TMP = pathlib.Path("/") / "tmp"

#: The package these names are re-exported from: callers and tests replace
#: ``directory_usage`` there, so the checks below measure through it.
_PACKAGE = __name__.rpartition(".")[0]


def directory_usage(path: pathlib.Path) -> tuple[int, int]:
    """The total and free bytes on the mount that holds ``path``.

    ``shutil.disk_usage`` reports the whole mount the folder lies on, not the
    folder itself; ``forms.dir_size`` reports the folder alone. The doctor and
    the loop's disk gate both reason about the mount (free space before a
    delivery), so this returns the mount's two figures. A non-existent path
    yields zeros: ``/tmp`` and the work folder always exist on a real rig, and
    a test that points at a missing folder gets a clean ``(0, 0)``.
    """
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return (0, 0)
    return (usage.total, usage.free)


def _measure(path: pathlib.Path) -> tuple[int, int]:
    """Measure ``path`` through the package's ``directory_usage``, as patched."""
    package = sys.modules.get(_PACKAGE)
    measure = getattr(package, "directory_usage", directory_usage)
    return measure(path)


def _mounts(scratch_root: pathlib.Path | None) -> tuple[tuple[str, pathlib.Path], ...]:
    """The work folder's mount and /tmp, each with the name a reader sees."""
    # the work folder itself is the composition root's setting; the default is
    # the state folder's work/scratch (DEL-R28)
    root = scratch_root if scratch_root is not None else forms.scratch_dir()
    return (("work folder", root), (str(_TMP), _TMP))


def scratch_warning(scratch_root: pathlib.Path | None = None) -> str | None:
    """A line naming which of the work folder or /tmp is over 80 % full, or None.

    The doctor's disk row and the loop's pause both read the same warning rule
    (t-GH-823 AC3): a mount more than 80 % full is a note an operator should
    see before more deliveries run, because the local checks write into the
    work folder and the engine needs room to start. None means neither is too
    full, so the row reads ok and the loop does not pause.
    """
    full: list[str] = []
    for name, path in _mounts(scratch_root):
        total, free = _measure(path)
        if total <= 0 or free < 0:
            continue
        used = total - free
        if used / total > SCRATCH_WARN_FRACTION:
            full.append(name)
    if not full:
        return None
    names = " and ".join(full)
    verb = "is" if len(full) == 1 else "are"
    return f"{names} {verb} more than {int(SCRATCH_WARN_FRACTION * 100)} % full"


def scratch_pause_reason(scratch_root: pathlib.Path | None = None) -> str | None:
    """Why the loop should not start a delivery, or None when it may.

    t-GH-823 AC3: a delivery must not start when the work folder's disk or
    /tmp has less than :data:`SCRATCH_MIN_FREE_BYTES` free, because the engine
    starts and the checks write there; the loop then pauses with this reason
    instead of starting a delivery. None means both mounts have room, so a
    delivery may start.
    """
    for name, path in _mounts(scratch_root):
        total, free = _measure(path)
        # A folder not made yet reads (0, 0): that is no measure, not a full
        # disk, and it must never pause the loop for good.
        if total <= 0:
            continue
        if 0 <= free < SCRATCH_MIN_FREE_BYTES:
            gib = SCRATCH_MIN_FREE_BYTES / (1024 * 1024 * 1024)
            return f"{name} has less than {gib:g} GB free; pausing instead of starting a delivery"
    return None


def _owner_is_dead(folder: pathlib.Path) -> bool:
    """True only when ``folder``'s owner marker names a process that is gone."""
    marker = folder / SCRATCH_OWNER_FILE
    if not marker.is_file():
        return False  # not dev-org's own scratch shape; never delete it
    try:
        owner = int(marker.read_text(encoding="utf-8").strip())
    except OSError, ValueError:
        return False  # unreadable or malformed; never delete on a guess
    try:
        os.kill(owner, 0)
    except ProcessLookupError:
        return True  # the owner is gone; this scratch is dead
    except PermissionError:
        return False  # someone else's process; never delete
    return False  # the owner is still alive; this is a live attempt


def clean_scratch(scratch_root: pathlib.Path | None = None) -> int:
    """Remove scratch a dead attempt left; return the bytes freed.

    The loop runs this at start-up (t-GH-823 AC2): one subfolder per attempt
    keeps everything that attempt made, and when the attempt ends its own
    cleanup removes it. What is left at a loop start belongs to an attempt
    that is no longer running — its owner process is gone. Only a folder whose
    owner marker names a dead process is removed, so a live delivery's scratch
    is never touched; a folder with no marker, or whose owner is still alive,
    is left alone. The bytes freed are returned so the caller can say in the
    log how much it cleaned.
    """
    root = scratch_root if scratch_root is not None else forms.scratch_dir()
    if not root.is_dir():
        return 0
    freed = 0
    for folder in root.iterdir():
        if not folder.is_dir() or not _owner_is_dead(folder):
            continue
        freed += forms.dir_size(folder)
        shutil.rmtree(folder, ignore_errors=True)
    return freed
