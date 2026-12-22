#!/usr/bin/env python3
"""Find the tests that will start to fail on a later date (issue #2664).

A test can hold fixed dates while the code it runs reads today's date. It
passes until a certain day, then fails although nobody changed anything. This
script runs the tests with the clock set ahead, and names each test that fails
there but passes with the real clock.

It runs the tests up to three times. The first run has the later date. Only
the files with a failure run again: once with the real clock, to leave out
tests that fail today too, and once more with the later date, to leave out
tests that fail only now and then.

Usage: ``python scripts/run_tests_on_a_later_date.py [--days N] [path ...]``,
from the project's root. Further pytest options go in ``PYTEST_ADDOPTS``; they
may not turn off pytest's cache, which is where the failures are read from.
The exit status is 0 when no such test was found, 1 when one was, and 2 when
the tests could not be run.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

#: How far ahead the clock is set when nothing else is asked for.
DAYS_AHEAD = 60

#: Settings without which the shifted clock itself makes sound tests fail:
#: file times stay real, and so does the clock that only measures durations.
FAKETIME_SETTINGS = {"NO_FAKE_STAT": "1", "FAKETIME_DONT_FAKE_MONOTONIC": "1"}

#: pytest's exit statuses for "all passed", "some failed" and "no tests found".
_PASSED, _FAILED, _NO_TESTS = 0, 1, 5


class TestRunError(RuntimeError):
    """The tests could not be run, so nothing is known about them."""

    __test__ = False


def failed_tests(paths: Sequence[str], *, days: int, scratch: Path) -> set[str]:
    """Run the tests in ``paths`` with the clock ``days`` ahead; return the ids that failed.

    ``scratch`` is a folder of the run's own. With a shifted clock pytest takes
    other runs' temporary folders for old ones and deletes them.
    """
    scratch.mkdir()
    cache = scratch / "cache"
    options = ["-q", "--continue-on-collection-errors", "-o", f"cache_dir={cache}"]
    command = [sys.executable, "-m", "pytest", *options, f"--basetemp={scratch / 'tmp'}", *paths]
    if days:
        command = ["faketime", "-f", f"+{days}d", *command]
    status = subprocess.run(command, env=os.environ | FAKETIME_SETTINGS, check=False).returncode  # noqa: S603
    if status == _PASSED:
        return set()
    record = cache / "v" / "cache" / "lastfailed"
    if status != _FAILED or not record.is_file():
        msg = f"pytest ended with status {status} and named no failed test"
        raise TestRunError(msg)
    return set(json.loads(record.read_text(encoding="utf-8")))


def date_bound_tests(paths: Sequence[str], *, days: int, scratch: Path) -> list[str]:
    """The tests that fail ``days`` ahead, twice, and do not fail with the real clock."""
    later = failed_tests(paths, days=days, scratch=scratch / "later")
    if not later:
        return []
    files = sorted({test.partition("::")[0] for test in later})
    suspects = later - failed_tests(files, days=0, scratch=scratch / "today")
    if not suspects:
        return []
    return sorted(suspects & failed_tests(files, days=days, scratch=scratch / "again"))


def main(argv: Sequence[str] | None = None) -> int:
    """Run the tests on the later date and report what fails only there."""
    parser = argparse.ArgumentParser(description="Find the tests that will fail on a later date.")
    parser.add_argument("--days", type=int, default=DAYS_AHEAD, help="how many days ahead to set the clock")
    parser.add_argument("paths", nargs="*", help="test files or folders; the whole suite when left out")
    asked = parser.parse_args(argv)
    if shutil.which("faketime") is None:
        sys.stderr.write("::error::the program faketime is not installed; it sets the clock ahead\n")
        return 2
    try:
        with tempfile.TemporaryDirectory(prefix="later-") as scratch:
            found = date_bound_tests(asked.paths, days=asked.days, scratch=Path(scratch))
    except TestRunError as error:
        sys.stderr.write(f"::error::{error}\n")
        return 2
    for test in found:
        sys.stdout.write(f"::error::{test} passes today and fails {asked.days} days from now\n")
    if not found:
        sys.stdout.write(f"No test passes today and fails {asked.days} days from now.\n")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
