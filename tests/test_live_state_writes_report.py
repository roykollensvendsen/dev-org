"""The session report counts the snapshot-only changes no one writer was named for (DEL-R38, issue #5281).

The folder snapshot sometimes names the one test that wrote a change and
sometimes cannot. The report ends on ``unexplained writes: <n>`` and the
session's JUnit file carries the same count, so the case for a mount sandbox
rests on a number added up across CI runs.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING
from xml.etree.ElementTree import Element, XMLPullParser

import _live_folders_guard as guard
import child_process_starts
import live_state_writes

if TYPE_CHECKING:
    import pytest

_FIRST = "suite/test_first.py::test_runs_a_shell"
_SECOND = "suite/test_second.py::test_runs_another_shell"

#: How long a child and a later change stand apart, well beyond the guard's slack.
_GAP = 0.3

#: An inner suite whose one test leaves a snapshot-only change with no writer named.
_INNER_TEST = """
import live_state_writes

def test_leaves_one_unexplained_change():
    live_state_writes.record_outside("created", "/stand-in/operator-state/leak", "inner::test")
"""


def _shell_as(test: str, script: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run ``script`` in a shell child started under ``test``'s name, then end that test."""
    monkeypatch.setenv(child_process_starts.CURRENT_TEST_ENV, test)
    # Without the shell run log, so only the child's start and lifetime can name it (issue #5444).
    monkeypatch.delenv("DEVORG_SHELL_SHIM_LOG", raising=False)
    subprocess.run(["sh", "-c", script], check=True)
    child_process_starts.finish(test)


def _fresh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, dict[str, guard.Stamp]]:
    """A throwaway copy of the folders, no child of another worker, and no earlier start."""
    monkeypatch.setattr(guard, "live_child_tests", tuple)
    child_process_starts.take()
    child_process_starts.take_commands()
    stand_in = tmp_path / "operator-state"
    stand_in.mkdir()
    return stand_in, guard.snapshot((str(stand_in),))


def _last_line(test: str, stand_in: Path, before: dict[str, guard.Stamp]) -> str:
    """Judge the stand-in folder against ``before`` and give the session report's last line."""
    after = guard.snapshot((str(stand_in),))
    live_state_writes.begin_session()
    try:
        guard.judge(test, before, after, (test,))
        return live_state_writes.session_report("kept line").splitlines()[-1]
    finally:
        live_state_writes.begin_session()


def test_a_session_without_changes_ends_on_zero_unexplained_writes() -> None:
    live_state_writes.begin_session()
    assert live_state_writes.session_report("kept line").splitlines()[-1] == "unexplained writes: 0"


def test_two_suspect_children_and_no_time_match_count_one_unexplained_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    stand_in, before = _fresh(tmp_path, monkeypatch)
    _shell_as(_FIRST, "true", monkeypatch)
    _shell_as(_SECOND, "true", monkeypatch)
    time.sleep(_GAP)
    (stand_in / "written-later").write_text("leak\n", encoding="utf-8")
    assert _last_line(request.node.nodeid, stand_in, before) == "unexplained writes: 1"


def test_a_change_that_fits_one_suspect_child_counts_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    stand_in, before = _fresh(tmp_path, monkeypatch)
    _shell_as(_SECOND, f"echo leak > '{stand_in}/written-by-shell'", monkeypatch)
    assert _last_line(request.node.nodeid, stand_in, before) == "unexplained writes: 0"


def _junit_count(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, *args: str) -> str | None:
    """Run the inner suite with the folder guard loaded and read the count from its JUnit file."""
    pytester.makepyfile(test_inner=_INNER_TEST)
    tests_dir = str(Path(__file__).parent)
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([tests_dir, os.environ.get("PYTHONPATH", "")]))
    junit = pytester.path / "junit.xml"
    pytester.runpytest_subprocess(
        "-p", "_live_folders_guard", "-p", "no:randomly", f"--junitxml={junit}", *args
    )
    return _property(junit, live_state_writes.UNEXPLAINED_PROPERTY)


def _property(junit: Path, name: str) -> str | None:
    """The value of the session property ``name`` in a JUnit file, or None when it is missing."""
    parser: XMLPullParser[Element] = XMLPullParser(events=("start",))
    parser.feed(junit.read_bytes())
    parser.close()
    elements = [event[-1] for event in parser.read_events() if isinstance(event[-1], Element)]
    found = [element.get("value") for element in elements if element.get("name") == name]
    return found[0] if found else None


def test_the_count_is_written_into_the_session_s_junit_properties(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _junit_count(pytester, monkeypatch) == "1"


def test_parallel_workers_add_their_counts_into_the_controller_s_junit_file(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _junit_count(pytester, monkeypatch, "-n", "2") == "1"
