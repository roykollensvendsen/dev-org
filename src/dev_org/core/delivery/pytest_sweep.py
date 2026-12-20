"""Remove the test runner's old run folders from the temporary disk (issue #1882).

Each test run leaves a numbered ``pytest-N`` folder under
``pytest-of-<user>`` in the temporary folder. The runner keeps only its last
few, but many runs side by side never prune each other's. On 19 Dec 388 old
runs held 5.2 GB of a 16 GB temporary disk. The loop's start-up scratch
sweep removes every run folder older than a day; a run that old is no
longer running.
"""

from __future__ import annotations

import contextlib
import pathlib
import shutil
import tempfile
import time

from dev_org.state import forms

#: A run folder untouched for this many seconds is no longer running.
PYTEST_RUN_MAX_AGE_S = 24 * 60 * 60


def sweep_old_pytest_runs(
    root: pathlib.Path | None = None,
    *,
    max_age_s: float = PYTEST_RUN_MAX_AGE_S,
    now: float | None = None,
) -> tuple[int, int]:
    """Remove ``pytest-of-*/pytest-N`` folders older than ``max_age_s``; return (count, bytes).

    ``root`` is the temporary folder (the system's when None). A link, such as
    the runner's ``pytest-current``, is never followed or removed.
    """
    base = root if root is not None else pathlib.Path(tempfile.gettempdir())
    cutoff = (now if now is not None else time.time()) - max_age_s
    count = freed = 0
    for owner in sorted(base.glob("pytest-of-*")):
        if owner.is_symlink() or not owner.is_dir():
            continue
        for run in sorted(owner.glob("pytest-*")):
            if run.is_symlink() or not run.is_dir():
                continue
            with contextlib.suppress(OSError):
                if run.stat().st_mtime >= cutoff:
                    continue
                size = forms.dir_size(run)
                shutil.rmtree(run, ignore_errors=True)
                if not run.exists():
                    count += 1
                    freed += size
    return count, freed


def sweep_old_trace_copies(
    root: pathlib.Path | None = None,
    *,
    max_age_s: float = PYTEST_RUN_MAX_AGE_S,
    now: float | None = None,
) -> tuple[int, int]:
    """Remove ``tmp*`` folders that hold only a ``follow.jsonl`` older than ``max_age_s``.

    On 19 Dec about 50 such folders, each a 121 MB made-up trace, held 6.2 GB
    of the temporary disk. Their writer is not in this repository's code, so
    the sweep removes what is left once it is a day old. Any other folder is
    left alone.
    """
    base = root if root is not None else pathlib.Path(tempfile.gettempdir())
    cutoff = (now if now is not None else time.time()) - max_age_s
    count = freed = 0
    for folder in sorted(base.glob("tmp*")):
        if folder.is_symlink() or not folder.is_dir():
            continue
        with contextlib.suppress(OSError):
            entries = list(folder.iterdir())
            trace = folder / "follow.jsonl"
            if entries != [trace] or trace.is_symlink() or trace.stat().st_mtime >= cutoff:
                continue
            size = trace.stat().st_size
            shutil.rmtree(folder, ignore_errors=True)
            if not folder.exists():
                count += 1
                freed += size
    return count, freed
