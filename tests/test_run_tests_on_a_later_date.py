"""Tests that will fail on a later date are found before that date (issue #2664).

A scheduled workflow runs the suite with the clock set 60 days ahead. These
tests plant a sample test that is bound to its date and check that the script
names it, and they read the workflow so a later edit cannot quietly drop the
schedule or put the run in the way of a pull request.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Sequence

ROOT = Path(__file__).parent.parent
SCRIPT = ROOT / "scripts" / "run_tests_on_a_later_date.py"
WORKFLOW = ROOT / ".github" / "workflows" / "later-date.yml"

_spec = importlib.util.spec_from_file_location("run_tests_on_a_later_date", SCRIPT)
assert _spec is not None
assert _spec.loader is not None
later_date = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(later_date)

#: What a surrounding run may have set that must not reach the planted one: its
#: pytest options, and the shifted clock of the scheduled run itself.
OUTER_SETTINGS = ("PYTEST_", "FAKETIME", "LD_PRELOAD", "COV_")

#: One test counts seven days back from today, the other from a fixed day. The
#: third fails on every date, so it is broken but not bound to a date.
SAMPLE = """
import datetime as dt

COMMITTED = dt.date.fromisoformat("{today}")


def in_the_last_week(today):
    return today - COMMITTED <= dt.timedelta(days=7)


def test_reads_todays_date():
    assert in_the_last_week(dt.date.today())


def test_has_a_fixed_clock():
    assert in_the_last_week(COMMITTED)


def test_is_broken_on_every_date():
    assert False
"""

needs_faketime = pytest.mark.skipif(
    shutil.which("faketime") is None,
    reason="faketime is not installed here; the later-date workflow runs this test",
)


def _real_clock_environment() -> dict[str, str]:
    return {name: value for name, value in os.environ.items() if not name.startswith(OUTER_SETTINGS)}


def _run_on_the_sample(folder: Path, *tests: str) -> subprocess.CompletedProcess[str]:
    """Plant the sample, dated today by the real clock, and run the script on it."""
    env = _real_clock_environment()
    today = subprocess.run(["date", "+%F"], env=env, capture_output=True, text=True, check=True).stdout
    (folder / "pytest.ini").write_text("[pytest]\n")
    (folder / "test_sample.py").write_text(SAMPLE.format(today=today.strip()))
    command = [sys.executable, str(SCRIPT), *(f"test_sample.py::{test}" for test in tests)]
    return subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True, check=False)


def _reported(result: subprocess.CompletedProcess[str]) -> list[str]:
    return re.findall(r"^::error::(\S+) passes today", result.stdout, re.MULTILINE)


@needs_faketime
def test_only_the_sample_that_reads_todays_date_is_reported(tmp_path: Path) -> None:
    """The planted test is named; the one with a fixed clock is not, nor the broken one."""
    result = _run_on_the_sample(tmp_path)
    assert result.returncode == 1, result.stdout + result.stderr
    assert _reported(result) == ["test_sample.py::test_reads_todays_date"]


@needs_faketime
def test_the_sample_with_a_fixed_clock_passes_the_run(tmp_path: Path) -> None:
    result = _run_on_the_sample(tmp_path, "test_has_a_fixed_clock")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "No test passes today and fails 60 days from now." in result.stdout


@needs_faketime
def test_a_run_that_finds_no_tests_to_run_is_not_a_pass(tmp_path: Path) -> None:
    """A misspelt name runs nothing, and that must not look like a clean result."""
    result = _run_on_the_sample(tmp_path, "test_that_does_not_exist")
    assert result.returncode == 2, result.stdout + result.stderr
    assert "named no failed test" in result.stderr


def test_a_test_that_fails_only_now_and_then_is_not_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a test that fails on the later date both times, and not today, is named."""
    asked: list[tuple[list[str], int]] = []
    answers = iter([{"a.py::dated", "a.py::shaky", "b.py::broken"}, {"b.py::broken"}, {"a.py::dated"}])

    def failed_tests(paths: Sequence[str], *, days: int, scratch: Path) -> set[str]:
        assert scratch.parent == tmp_path
        asked.append((list(paths), days))
        return next(answers)

    monkeypatch.setattr(later_date, "failed_tests", failed_tests)
    assert later_date.date_bound_tests([], days=60, scratch=tmp_path) == ["a.py::dated"]
    assert asked == [([], 60), (["a.py", "b.py"], 0), (["a.py", "b.py"], 60)]


def _triggers() -> str:
    """The workflow's ``on:`` block, without its comments."""
    match = re.search(r"^on:\n(.*?)(?=^\S)", WORKFLOW.read_text(), re.MULTILINE | re.DOTALL)
    assert match, "later-date.yml has no `on:` block"
    return re.sub(r"\s*#.*", "", match.group(1))


def test_the_whole_suite_runs_every_week_with_the_clock_60_days_ahead() -> None:
    """A weekly time is set, and the run names no path, so it takes the whole suite."""
    assert re.search(r'^    - cron: "\d+ \d+ \* \* [0-6]"$', _triggers(), re.MULTILINE)
    command = r"^\s+run: uv run python scripts/run_tests_on_a_later_date\.py --days 60$"
    assert re.search(command, WORKFLOW.read_text(), re.MULTILINE)


def test_the_run_never_starts_for_a_pull_request() -> None:
    """It starts by the clock or by hand, and its job has no required check's name.

    The checks that main requires are ``commits`` and ``checks (3.14)``.
    """
    started_by = re.findall(r"^  ([a-z_]+):", _triggers(), re.MULTILINE)
    assert sorted(started_by) == ["schedule", "workflow_dispatch"]
    jobs = WORKFLOW.read_text().partition("\njobs:\n")[2]
    assert re.findall(r"^  ([a-z-]+):$", jobs, re.MULTILINE) == ["later-date"]
    assert not re.search(r"^    name:", jobs, re.MULTILINE)
