"""The terminal view's own tests finish within a minute (issue #5057, epic #1026).

A delivery to the view runs only the tests the view's ``module.toml`` names
(MOD-R4). This test runs exactly those, in a child process, with the parallel
command ``dev-org check`` uses, and fails when they take more than a minute on
the machine running them. The failure names the five slowest tests and their
times, read from the child's JUnit report, so the cause shows without a rerun.
"""

from __future__ import annotations

import subprocess
import sys
import time
import tomllib
from pathlib import Path
from xml.etree.ElementTree import XMLPullParser

import pytest
from _nested_run import plain_env

from dev_org.entries.commands.check import check_workers

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "src" / "dev_org" / "entries" / "tui" / "module.toml"
# 27 December, on main at commit fc2e13fde: 230.8 s for 375 tests on 3
# workers, 12 cores at a load average of 15. Until the view's tests meet the
# limit the check is a strict expected failure; when it passes, take the mark off.
LIMIT_SECONDS = 60.0
MEASURED_ON_MAIN_SECONDS = 230.8
# The child gets five times the goal. After the test move of 30.12 the view's
# folder held many more tests, and a 900 s wait used half of a CI group's
# 30 minutes, so group 4 of PR #6032 was cancelled twice. Running out of time
# is a failure of this strict expected failure, as a slow run is.
CHILD_SECONDS = 5 * LIMIT_SECONDS
# This test of the older folder check runs the view's tests again itself; left
# in, the measured run would time the view's tests twice.
NESTED_RUN = "src/dev_org/entries/tui/tests/test_tui_owns_its_folder.py::test_the_views_own_tests_run_alone_in_under_a_minute"


def module_tests(module_file: Path = MODULE) -> list[str]:
    """The test folders and files the view's module file names."""
    return list(tomllib.loads(module_file.read_text(encoding="utf-8"))["module"]["tests"])


def check_command(workers: int, junit: Path, targets: list[str]) -> list[str]:
    """The pytest command of ``dev-org check``'s test gate, narrowed to ``targets``."""
    return [sys.executable, "-m", "pytest", "-q", "-n", str(workers), f"--junitxml={junit}", *targets]


def case_times(junit: Path) -> dict[str, float]:
    """Each test's time from a JUnit report, keyed by its class path and name."""
    parser = XMLPullParser(events=("end",))
    parser.feed(junit.read_text(encoding="utf-8"))
    cases = [element for _event, element in parser.read_events() if element.tag == "testcase"]
    return {f"{case.get('classname')}::{case.get('name')}": float(case.get("time", 0)) for case in cases}


def slowest_note(times: dict[str, float], count: int = 5) -> str:
    """The ``count`` slowest tests with their times, one per line, slowest first."""
    ranked = sorted(times.items(), key=lambda item: item[1], reverse=True)[:count]
    return "\n".join(f"{seconds:6.1f} s  {name}" for name, seconds in ranked)


def test_slowest_note_names_the_five_slowest_with_their_times():
    times = {f"t{index}": float(index) for index in range(8)}
    note = slowest_note(times)
    assert note.splitlines() == [f"{index:6.1f} s  t{index}" for index in (7, 6, 5, 4, 3)]


def test_case_times_reads_each_test_from_a_junit_report(tmp_path):
    junit = tmp_path / "junit.xml"
    junit.write_text(
        '<testsuites><testsuite><testcase classname="a.b" name="test_x" time="1.5"/>'
        '<testcase classname="a.c" name="test_y" time="0.2"/></testsuite></testsuites>',
        encoding="utf-8",
    )
    assert case_times(junit) == {"a.b::test_x": 1.5, "a.c::test_y": 0.2}


def test_the_measured_run_takes_the_module_files_tests_and_the_checks_command(tmp_path):
    junit = tmp_path / "junit.xml"
    command = check_command(3, junit, module_tests())
    assert command[1:6] == ["-m", "pytest", "-q", "-n", "3"]
    assert "src/dev_org/entries/tui/tests" in command
    assert "src/dev_org/entries/tui/tests/test_tui_owns_its_folder.py" in command


@pytest.mark.speed
@pytest.mark.xfail(
    strict=True,
    reason=f"{MEASURED_ON_MAIN_SECONDS} s on main on 27 December; the goal is {LIMIT_SECONDS:.0f} s",
)
def test_the_views_module_tests_finish_within_a_minute(tmp_path):
    junit = tmp_path / "junit.xml"
    workers, _reason = check_workers.current()
    command = [*check_command(workers, junit, module_tests()), "--deselect", NESTED_RUN]
    started = time.monotonic()
    done = subprocess.run(
        command, cwd=ROOT, env=plain_env(), capture_output=True, text=True, check=False, timeout=CHILD_SECONDS
    )
    elapsed = time.monotonic() - started
    assert junit.is_file(), done.stdout[-2000:] + done.stderr[-2000:]
    times = case_times(junit)
    assert times, done.stdout[-2000:]
    assert elapsed <= LIMIT_SECONDS, (
        f"the view's {len(times)} module tests took {elapsed:.1f} s on {workers} workers, "
        f"over {LIMIT_SECONDS:.0f} s; the five slowest:\n{slowest_note(times)}"
    )
