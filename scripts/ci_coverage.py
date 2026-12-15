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
import subprocess
import sys
from pathlib import Path

#: The environment variable naming the directory of downloaded artifacts.
_ARTIFACTS_ENV = "CI_COVERAGE_ARTIFACTS_DIR"
#: Fallback directory name, matching the workflow's download path.
_DEFAULT_ARTIFACTS_DIR = "coverage-artifacts"


def coverage_data_files(root: Path) -> list[Path]:
    """Every ``.coverage`` data file under a downloaded-artifacts directory.

    The download step keeps each group's artifact in its own subdirectory
    (``coverage-1/.coverage``, ``coverage-2/.coverage``, and so on), so a
    recursive walk collects exactly one data file per group that ran. Sorting
    keeps the order stable across runs; neither pytest nor coverage orders the
    matrix.
    """
    return sorted(root.rglob(".coverage"))


def combine_and_report(files: list[Path], root: Path | None = None) -> int:
    """Merge the per-group data files and print one whole-suite total.

    The merge reads each file and writes the combined data back to the
    repository's default ``.coverage``, then prints the per-module report with
    its TOTAL line. The source paths are absolute and point at this checkout,
    so the merge and report run from the same root the groups used.
    """
    root = root or Path(__file__).resolve().parent.parent
    # The file list is this script's own arguments, never a user's text, so the
    # S603 marker on this subprocess.run is the allowance, not a real risk.
    command = ["uv", "run", "coverage", "combine", *[str(f) for f in files]]
    combined = subprocess.run(command, cwd=root, capture_output=True, text=True, check=False)  # noqa: S603
    if combined.returncode != 0:
        print(combined.stderr[-2000:])  # noqa: T201
        msg = f"coverage combine failed ({combined.returncode}): {command}"
        raise SystemExit(msg)
    report_command = ["uv", "run", "coverage", "report"]
    reported = subprocess.run(report_command, cwd=root, capture_output=True, text=True, check=False)  # noqa: S603
    if reported.stdout:
        print(reported.stdout.rstrip())  # noqa: T201
    return reported.returncode


def main() -> int:
    """Read the artifacts directory, combine what was downloaded, and report."""
    directory = os.environ.get(_ARTIFACTS_ENV, _DEFAULT_ARTIFACTS_DIR).strip()
    root_dir = Path(directory)
    data_files = coverage_data_files(root_dir)
    if not data_files:
        print(  # noqa: T201
            "::error::no coverage data file was uploaded by any group; the combine has nothing to work on"
        )
        return 1
    names = ", ".join(f.name for f in data_files)
    print(f"::notice::combining coverage from {len(data_files)} group(s): {names}")  # noqa: T201
    return combine_and_report(data_files)


if __name__ == "__main__":
    sys.exit(main())
