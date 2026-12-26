"""Remove the test runner's old run folders from the temporary disk (issue #1882).

Each test run leaves a numbered ``pytest-N`` folder under
``pytest-of-<user>`` in the temporary folder. The runner keeps only its last
few, but many runs side by side never prune each other's. On 19 Dec 388 old
runs held 5.2 GB of a 16 GB temporary disk. The loop's start-up scratch
sweep removes every run folder older than three hours (issue #3437); no
test run lasts that long.
"""

from __future__ import annotations

import dataclasses
import pathlib
import shutil
import tempfile
import time

from dev_org.state import forms

#: A run folder untouched for this many seconds is no longer running (issue #3437).
PYTEST_RUN_MAX_AGE_S = 3 * 60 * 60

#: A trace copy untouched for this many seconds is no longer read.
TRACE_COPY_MAX_AGE_S = 24 * 60 * 60


def _folders(base: pathlib.Path, pattern: str) -> list[pathlib.Path]:
    """The real folders under ``base`` matching ``pattern``; a link is never followed."""
    return [p for p in sorted(base.glob(pattern)) if p.is_dir() and not p.is_symlink()]


def _older(path: pathlib.Path, cutoff: float) -> bool:
    """Whether ``path`` was last changed before ``cutoff``; unreadable counts as fresh."""
    try:
        return path.stat().st_mtime < cutoff
    except OSError:
        return False


@dataclasses.dataclass(frozen=True)
class PytestSweep:
    """What one sweep of the test runner's folders did (issue #4888).

    ``removed`` counts every folder that went, run and garbage folders alike;
    ``garbage`` is how many of them were ``garbage-*``. ``failed`` names each
    folder that stayed, with the reason its removal gave.
    """

    removed: int = 0
    garbage: int = 0
    freed_bytes: int = 0
    failed: tuple[tuple[str, str], ...] = ()


def _remove_one(folder: pathlib.Path) -> str | None:
    """Remove ``folder``; return None when it went, else the first error's reason."""
    errors: list[str] = []
    shutil.rmtree(folder, onexc=lambda _f, path, exc: errors.append(f"{path}: {exc}"))
    if not folder.exists():
        return None
    return errors[0] if errors else "the folder is still there"


def _sweep(folders: list[pathlib.Path]) -> PytestSweep:
    """Remove each folder; count what went, its bytes, and each failure's reason."""
    count = garbage = freed = 0
    failed: list[tuple[str, str]] = []
    for folder in folders:
        size = forms.dir_size(folder)
        reason = _remove_one(folder)
        if reason is not None:
            failed.append((str(folder), reason))
            continue
        count += 1
        garbage += folder.name.startswith("garbage-")
        freed += size
    return PytestSweep(count, garbage, freed, tuple(failed))


def _remove(folders: list[pathlib.Path]) -> tuple[int, int]:
    """Remove each folder; return how many went and the bytes they held."""
    swept = _sweep(folders)
    return swept.removed, swept.freed_bytes


def _cutoff(max_age_s: float, now: float | None) -> float:
    return (now if now is not None else time.time()) - max_age_s


def _temp_root(root: pathlib.Path | None) -> pathlib.Path:
    return root if root is not None else pathlib.Path(tempfile.gettempdir())


def sweep_old_pytest_runs(
    root: pathlib.Path | None = None,
    *,
    max_age_s: float = PYTEST_RUN_MAX_AGE_S,
    now: float | None = None,
) -> PytestSweep:
    """Remove ``pytest-N`` and ``garbage-*`` folders older than ``max_age_s`` under ``pytest-of-*``.

    ``root`` is the temporary folder (the system's when None). A link, such as
    the runner's ``pytest-current``, is never followed or removed. The runner
    renames a run folder it cannot delete to ``garbage-<uuid>`` and never comes
    back to it; on 26 Dec one held 101,000 files (issue #4888).
    """
    cutoff = _cutoff(max_age_s, now)
    old = [
        folder
        for owner in _folders(_temp_root(root), "pytest-of-*")
        for pattern in ("pytest-*", "garbage-*")
        for folder in _folders(owner, pattern)
        if _older(folder, cutoff)
    ]
    return _sweep(old)


def _only_an_old_trace(folder: pathlib.Path, cutoff: float) -> bool:
    """Whether ``folder`` holds nothing but a ``follow.jsonl`` changed before ``cutoff``."""
    trace = folder / "follow.jsonl"
    try:
        entries = list(folder.iterdir())
    except OSError:
        return False
    return entries == [trace] and not trace.is_symlink() and _older(trace, cutoff)


def sweep_old_trace_copies(
    root: pathlib.Path | None = None,
    *,
    max_age_s: float = TRACE_COPY_MAX_AGE_S,
    now: float | None = None,
) -> tuple[int, int]:
    """Remove ``tmp*`` folders that hold only a ``follow.jsonl`` older than ``max_age_s``.

    On 19 Dec about 50 such folders, each a 121 MB made-up trace, held 6.2 GB
    of the temporary disk. Their writer is not in this repository's code, so
    the sweep removes what is left once it is a day old. Any other folder is
    left alone.
    """
    cutoff = _cutoff(max_age_s, now)
    copies = [f for f in _folders(_temp_root(root), "tmp*") if _only_an_old_trace(f, cutoff)]
    return _remove(copies)
