"""The suite fails when the operator's live trace changed, naming the file (issue #6176).

LOG-R9 and DEL-R38 fix that tests never write to the operator's log, and that
after the whole suite its kept files hold the same bytes. ``_live_trace_guard``
takes the live ``follow.jsonl`` when the session starts and fails the session
when it differs at the end; these tests run small suites of their own under it.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import TYPE_CHECKING

import _live_trace_guard as guard
from _nested_run import child_pytest, isolated_env, plain_env

if TYPE_CHECKING:
    import pytest

TESTS_DIR = Path(__file__).resolve().parent

#: A suite of its own: one test appends a line to the live trace, one writes a
#: trace of its own in its temporary folder.
APPENDING_TESTS = textwrap.dedent(
    """
    import json
    from pathlib import Path

    import _live_trace_guard

    def test_appends_a_line():
        with _live_trace_guard.TRACE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"event": "loop.picked"}) + "\\n")

    def test_writes_its_own_trace(tmp_path):
        (tmp_path / "follow.jsonl").write_text('{"event": "loop.picked"}\\n')
    """
)

#: A suite of its own whose only test keeps to its own temporary folder.
QUIET_TESTS = textwrap.dedent(
    """
    def test_writes_its_own_trace(tmp_path):
        (tmp_path / "follow.jsonl").write_text('{"event": "loop.picked"}\\n')
    """
)

SEEDED = '{"event": "session.started", "task_id": "t-GH-99"}\n'


def _seeded_home(tmp_path: Path) -> Path:
    """A throwaway home whose dev-org config folder holds a live trace of one line."""
    home = tmp_path / "home"
    config = home / ".config" / "dev-org"
    config.mkdir(parents=True)
    (home / ".local" / "state" / "dev-org").mkdir(parents=True)
    (config / guard.TRACE_NAME).write_text(SEEDED, encoding="utf-8")
    return home


def _run_inner(tmp_path: Path, source: str, *extra: str) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Run ``source`` as a suite of its own under the guard; the result and the live trace."""
    home = _seeded_home(tmp_path)
    run = tmp_path / "run"
    run.mkdir()
    (run / "test_trace.py").write_text(source, encoding="utf-8")
    # A settings file of its own keeps the repository's conftest out when the
    # temporary folder lies inside the working copy.
    (run / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    moved = ("XDG_STATE_HOME", "XDG_CONFIG_HOME", "DEVORG_STATE_DIR", "DEVORG_CONFIG_DIR")
    env = {name: value for name, value in plain_env().items() if name not in moved}
    env["HOME"] = str(home)
    env["PYTHONPATH"] = os.pathsep.join([str(TESTS_DIR), env.get("PYTHONPATH", "")])
    args = ["-p", "_live_trace_guard", "-p", "no:randomly", "-p", "no:cacheprovider", *extra]
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-rA", *args, "test_trace.py"],
        cwd=run,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    return result, home / ".config" / "dev-org" / guard.TRACE_NAME


def test_a_test_appending_to_the_live_trace_fails_the_session_by_name(tmp_path: Path) -> None:
    """One appended line fails the run, naming the trace file and the test that wrote it."""
    result, trace = _run_inner(tmp_path, APPENDING_TESTS, "-p", "no:xdist")
    complaint = [line for line in result.stdout.splitlines() if "the operator's live trace" in line]
    assert result.returncode == 1, result.stdout + result.stderr
    assert "2 passed" in result.stdout, result.stdout
    assert complaint, result.stdout
    assert str(trace) in complaint[0]
    assert "test_trace.py::test_appends_a_line on worker main" in complaint[0]
    assert "test_writes_its_own_trace" not in complaint[0]


def test_an_append_in_a_parallel_worker_names_the_test_and_its_worker(tmp_path: Path) -> None:
    """In a parallel run the controller fails the session and names the worker's test."""
    result, trace = _run_inner(tmp_path, APPENDING_TESTS, "-n", "1")
    complaint = [line for line in result.stdout.splitlines() if "the operator's live trace" in line]
    assert result.returncode == 1, result.stdout + result.stderr
    assert complaint, result.stdout
    assert str(trace) in complaint[0]
    assert "test_trace.py::test_appends_a_line on worker gw0" in complaint[0]


def test_a_suite_that_keeps_to_its_own_trace_passes(tmp_path: Path) -> None:
    """A test writing a trace in its own temporary folder leaves the live one and the run green."""
    result, trace = _run_inner(tmp_path, QUIET_TESTS, "-p", "no:xdist")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "the operator's live trace" not in result.stdout
    assert trace.read_text(encoding="utf-8") == SEEDED


def test_the_whole_suite_runs_under_the_trace_guard(request: pytest.FixtureRequest) -> None:
    """The repository's own suite loads the guard, so every session is judged by it."""
    assert request.config.pluginmanager.has_plugin("_live_trace_guard")


def test_the_complaint_names_the_file_and_both_sizes(tmp_path: Path) -> None:
    """The failure text carries the file, its size before and after, and every suspect."""
    trace = tmp_path / guard.TRACE_NAME
    text = guard.complaint(trace, (b"a\n", 2), (b"a\nb\n", 4), ["t.py::test_x on worker gw3"])
    assert str(trace) in text
    assert "2 -> 4 bytes" in text
    assert "t.py::test_x on worker gw3" in text


def test_no_trace_is_watched_when_the_suite_runs_inside_the_real_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Beside the live loop, which appends all the time, the guard watches nothing."""
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path))
    (tmp_path / "work").mkdir()
    monkeypatch.chdir(tmp_path / "work")
    assert guard.live_trace() is None
    assert guard.take(None) is None


def test_the_backlog_regression_suite_leaves_the_live_trace_alone(tmp_path: Path) -> None:
    """The backlog scenarios journal into their own folders, so the guard passes for them.

    A child suite runs the backlog regression file with the repository's own
    guards, the trace guard among them, against a live trace seeded with one line.
    """
    config = Path(os.environ["DEVORG_CONFIG_DIR"])
    config.mkdir(parents=True, exist_ok=True)
    trace = config / guard.TRACE_NAME
    trace.write_text(SEEDED, encoding="utf-8")
    env = isolated_env(tmp_path)
    result = child_pytest(env, tmp_path, "-p", "no:randomly", "tests/test_backlog_suite.py", timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "the operator's live trace" not in result.stdout
    assert trace.read_text(encoding="utf-8") == SEEDED
