#!/usr/bin/env python3
"""Combine the group coverage files and print the whole-suite total (slice 4).

Once the suite runs in groups, a single group job sees only its own share of
the code, so its coverage figure is partial and meaningless on its own. Each
group uploads its ``.coverage`` as an artifact under its own name; the
aggregate job downloads them all and runs this script to merge the parts and
print the total, so the coverage figure again covers the whole suite. A run
with no data file is a broken workflow, not a quiet pass: the script fails
when no group uploaded anything.

There is deliberately no threshold here (a coverage "fail the build" number
is out of scope for slice 4); the script reports the total and never judges
it.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import coverage

#: The environment variable naming the directory of downloaded artifacts.
_ARTIFACTS_ENV = "CI_COVERAGE_ARTIFACTS_DIR"
#: Fallback directory name, matching the workflow's download path.
_DEFAULT_ARTIFACTS_DIR = "coverage-artifacts"
_ROOT = Path(__file__).resolve().parent.parent


def coverage_data_files(root: Path) -> list[Path]:
    """Every ``.coverage`` data file under a downloaded-artifacts directory.

    The download step keeps each group's artifact in its own subdirectory
    (``coverage-1/.coverage``, ``coverage-2/.coverage``, and so on), so a
    recursive walk collects exactly one data file per group that ran. Sorting
    keeps the order stable across runs.
    """
    return sorted(path for path in root.rglob(".coverage") if path.is_file())


def combine_and_report(files: list[Path], data_file: Path, config: Path = _ROOT / "pyproject.toml") -> float:
    """Merge the per-group data files into ``data_file`` and print the total.

    Coverage's own interface does the merge, with the project's settings
    (branch coverage, the measured source), so the figure matches what a
    single whole-suite run printed before the split. The inputs are kept, so
    a rerun of the step sees the same files. Returns the total percentage.
    """
    cov = coverage.Coverage(data_file=str(data_file), config_file=str(config))
    cov.combine([str(path) for path in files], keep=True)
    cov.save()
    return cov.report(file=sys.stdout)


def main() -> int:
    """Read the artifacts directory, combine what was downloaded, and report."""
    directory = Path(os.environ.get(_ARTIFACTS_ENV, _DEFAULT_ARTIFACTS_DIR).strip())
    data_files = coverage_data_files(directory)
    if not data_files:
        sys.stdout.write("::error::no group uploaded a coverage data file; there is nothing to combine\n")
        return 1
    sys.stdout.write(f"::notice::combining coverage from {len(data_files)} group(s)\n")
    total = combine_and_report(data_files, _ROOT / ".coverage")
    sys.stdout.write(f"::notice::whole-suite coverage {total:.1f}%\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
