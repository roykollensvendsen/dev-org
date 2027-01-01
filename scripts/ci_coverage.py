#!/usr/bin/env python3
"""Combine the group coverage files and print the whole-suite total (slice 4).

Once the suite runs in groups, a single group job sees only its own share of
the code, so its coverage figure is partial and meaningless on its own. Each
group uploads its ``.coverage`` as an artifact under its own name; the
aggregate job downloads them all and runs this script to merge the parts and
print the total, so the coverage figure again covers the whole suite. A run
with a missing data file is a broken workflow, not a quiet pass: given the
group count, the script fails and names every group that uploaded nothing,
and without it the script fails when no group uploaded anything.

There is deliberately no threshold here (a coverage "fail the build" number
is out of scope for slice 4); the script reports the total and never judges
it.

After the total comes one figure per module, lowest first, measured the way
``dev-org quality`` measures it, so a module that loses its tests is seen even
when the total hardly moves (issue #2678). The table goes to the run's summary
page, or to the log outside GitHub. It only informs: a table that cannot be
made is a warning, and the job still passes. The same figures are also kept in
a file, which ``coverage_change.py`` compares with main's (issue #2722).
"""

from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

import coverage

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import profile as quality_profile

#: The variable GitHub sets to the file that becomes the run's summary page.
_SUMMARY_ENV = "GITHUB_STEP_SUMMARY"
#: The environment variable naming the directory of downloaded artifacts.
_ARTIFACTS_ENV = "CI_COVERAGE_ARTIFACTS_DIR"
#: The environment variable naming the file the figures per module are kept in (issue #2722).
_FIGURES_ENV = "CI_COVERAGE_FIGURES"
#: Fallback directory name, matching the workflow's download path.
_DEFAULT_ARTIFACTS_DIR = "coverage-artifacts"
#: The environment variable carrying how many groups ran, so a missing one is named (issue #5129).
_GROUP_COUNT_ENV = "CI_GROUP_COUNT"
_ROOT = Path(__file__).resolve().parent.parent


def coverage_data_files(root: Path) -> list[Path]:
    """Every ``.coverage`` data file under a downloaded-artifacts directory.

    The download step keeps each group's artifact in its own subdirectory
    (``coverage-1/.coverage``, ``coverage-2/.coverage``, and so on), so a
    recursive walk collects exactly one data file per group that ran. Sorting
    keeps the order stable across runs.
    """
    return sorted(path for path in root.rglob(".coverage") if path.is_file())


def missing_groups(root: Path, count: int) -> list[int]:
    """The group numbers, 1 to ``count``, whose ``coverage-N/.coverage`` was not downloaded.

    A group that uploaded nothing would leave its share of the code out of
    the total without a word, so the combine names it and fails (issue #5129).
    """
    groups = range(1, count + 1)
    return [group for group in groups if not (root / f"coverage-{group}" / ".coverage").is_file()]


def group_count() -> int:
    """The number of groups the planning job split the suite into, or 0 when the workflow names none."""
    text = os.environ.get(_GROUP_COUNT_ENV, "").strip()
    return int(text) if text.isdigit() else 0


def report_missing(missing: list[int]) -> bool:
    """Print an error naming each missing group; True when none is missing."""
    if not missing:
        return True
    names = ", ".join(str(group) for group in missing)
    sys.stdout.write(
        f"::error::no coverage data file from group(s) {names}; the total would leave them out\n"
    )
    return False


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


def coverage_by_file(data_file: Path, config: Path = _ROOT / "pyproject.toml") -> dict[str, Any]:
    """The ``files`` map of coverage's JSON report on ``data_file``, the input of the quality measure."""
    cov = coverage.Coverage(data_file=str(data_file), config_file=str(config))
    cov.load()
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / "coverage.json"
        cov.json_report(outfile=str(report))
        return dict(json.loads(report.read_text(encoding="utf-8"))["files"])


def module_coverage(checkout: Path, files: dict[str, Any]) -> list[tuple[str, float | None]]:
    """Each module of ``checkout`` and its coverage, lowest first; those not measured (None) come last."""
    doc = quality.measure(
        checkout / "src" / "dev_org",
        files,
        adapter=PythonAdapter(),
        profile=quality_profile.load(checkout),
    )
    rows = [(str(m["module"]), m["coverage"]) for m in doc["modules"]]
    return sorted(rows, key=lambda row: (row[1] is None, row[1] or 0.0, row[0]))


def module_table(rows: list[tuple[str, float | None]]) -> str:
    """The rows as a Markdown table, which also reads well as plain text in a log."""
    lines = ["### Test coverage per module, lowest first", "", "| Module | Coverage |", "| --- | ---: |"]
    lines += [f"| `{name}` | {'not measured' if cov is None else f'{cov:.1f}%'} |" for name, cov in rows]
    return "\n".join(lines) + "\n"


def write_table(table: str) -> None:
    """Add the table to the run's summary page, or print it when there is no such page."""
    summary = os.environ.get(_SUMMARY_ENV, "").strip()
    if not summary:
        sys.stdout.write(table)
        return
    with Path(summary).open("a", encoding="utf-8") as page:
        page.write(table)


def keep_figures(rows: list[tuple[str, float | None]]) -> None:
    """Write the figures and their commit to the file the workflow names, if it names one."""
    target = os.environ.get(_FIGURES_ENV, "").strip()
    if not target:
        return
    figures = {"commit": os.environ.get("GITHUB_SHA", ""), "modules": dict(rows)}
    Path(target).write_text(json.dumps(figures, indent=2) + "\n", encoding="utf-8")


def show_modules(checkout: Path, data_file: Path) -> None:
    """Show and keep every module's coverage; whatever goes wrong is a warning, never a failed job."""
    try:
        rows = module_coverage(checkout, coverage_by_file(data_file))
        write_table(module_table(rows))
        keep_figures(rows)
    except Exception as error:
        logging.getLogger(__name__).exception("the coverage table per module failed")
        sys.stdout.write(f"::warning::no coverage table per module: {type(error).__name__}\n")


def main() -> int:
    """Read the artifacts directory, combine what was downloaded, and report."""
    directory = Path(os.environ.get(_ARTIFACTS_ENV, _DEFAULT_ARTIFACTS_DIR).strip())
    if not report_missing(missing_groups(directory, group_count())):
        return 1
    data_files = coverage_data_files(directory)
    if not data_files:
        sys.stdout.write("::error::no group uploaded a coverage data file; there is nothing to combine\n")
        return 1
    sys.stdout.write(f"::notice::combining coverage from {len(data_files)} group(s)\n")
    total = combine_and_report(data_files, _ROOT / ".coverage")
    sys.stdout.write(f"::notice::whole-suite coverage {total:.1f}%\n")
    show_modules(_ROOT, _ROOT / ".coverage")
    return 0


if __name__ == "__main__":
    sys.exit(main())
