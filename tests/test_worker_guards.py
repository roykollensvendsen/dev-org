"""The live-state guards still fail a test that runs in a parallel worker (epic #653).

DEL-R38 says the suite never touches the operator's live state, and DEL-R66
says it runs in parallel. CI runs it with several worker processes, so the
guards in ``conftest.py`` must catch a leak there too, not only in a single
process. Each proof here starts a small child pytest with two workers. The
child's live state folder and home are stand-ins in the test's own temporary
folder, so no proof ever touches the operator's real loop or log.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from _nested_run import plain_env

from dev_org.core.observe.log.log import STORE_FILENAME
from dev_org.foundation.state import forms

#: The repository root (``conftest.py``) and the shared tests folder (its helpers),
#: put on the child's import path so it loads ``conftest``.
_TESTS = Path(__file__).resolve().parent
_ROOT = _TESTS.parent

#: What the loop guard says when a test changed the operator's folders.
_LOOP_REFUSAL = (
    "this test changed the operator's dev-org folders, "
    "where the live loop reads its stop marker and writes its trace"
)

#: A child test that runs in a worker and only touches its own temporary folder.
_CLEAN = """
import os
def test_writes_only_its_own_folder(tmp_path):
    assert os.environ.get('PYTEST_XDIST_WORKER'), 'not in a parallel worker'
    (tmp_path / 'note.txt').write_text('mine', encoding='utf-8')
"""

#: A child test that writes the stand-in live loop's stop marker and hides the refusal.
_TOUCHES_THE_LOOP = """
import contextlib, os, pathlib
def test_touches_the_live_loop():
    assert os.environ.get('PYTEST_XDIST_WORKER'), 'not in a parallel worker'
    with contextlib.suppress(OSError):
        pathlib.Path('__MARKER__').write_text('', encoding='utf-8')
"""

#: A child test that appends to the stand-in live log through a process of its
#: own, which carries no audit hook, so only the log guard can catch it.
_WRITES_THE_LOG = """
import os, subprocess, sys
def test_writes_the_live_log():
    assert os.environ.get('PYTEST_XDIST_WORKER'), 'not in a parallel worker'
    line = "open('__STORE__', 'a', encoding='utf-8').write('leak\\\\n')"
    subprocess.run([sys.executable, '-c', line], check=True)
"""


def _live_state(tmp_path: Path) -> Path:
    """The child's stand-in for the operator's live state folder, with its log folder."""
    state = tmp_path / "live-state"
    forms.log_dir(state).mkdir(parents=True)
    return state


def _child_env(tmp_path: Path, state: Path) -> dict[str, str]:
    """An environment whose home, state and config folders all lie in ``tmp_path``."""
    env = {k: v for k, v in plain_env().items() if not k.startswith(("XDG_", "DEVORG_"))}
    path = os.pathsep.join(p for p in (str(_ROOT), str(_TESTS), env.get("PYTHONPATH", "")) if p)
    home = tmp_path / "home"
    home.mkdir()
    return {**env, "HOME": str(home), forms.STATE_DIR_ENV: str(state), "PYTHONPATH": path}


def _run_child(tmp_path: Path, state: Path, tests: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run ``tests`` (file name to source) in a child pytest with two workers."""
    suite = tmp_path / "child-suite"
    suite.mkdir()
    for name, source in tests.items():
        (suite / name).write_text("from __future__ import annotations\n" + source, encoding="utf-8")
    plugins = ("-p", "no:cacheprovider", "-p", "no:randomly", "-p", "conftest")
    command = [sys.executable, "-m", "pytest", "-q", "-rfE", "-n", "2", *plugins, "--rootdir", str(suite)]
    return subprocess.run(
        [*command, str(suite)],
        cwd=suite,
        env=_child_env(tmp_path, state),
        capture_output=True,
        text=True,
        check=False,
    )


def _lines_naming(report: str, test: str) -> list[str]:
    """The lines of the child's summary that name ``test`` as failed or in error."""
    return [line for line in report.splitlines() if line.startswith(("FAILED", "ERROR")) and test in line]


def test_a_worker_that_touches_the_live_loop_fails_by_name(tmp_path: Path) -> None:
    """A worker's test that writes the live loop's stop marker fails, even when it hides the refusal."""
    state = _live_state(tmp_path)
    marker = forms.loop_stop_path(state)
    done = _run_child(
        tmp_path,
        state,
        {
            "test_clean.py": _CLEAN,
            "test_loop.py": _TOUCHES_THE_LOOP.replace("__MARKER__", str(marker)),
        },
    )
    report = done.stdout + done.stderr
    assert done.returncode != 0, report
    assert _lines_naming(report, "test_loop.py::test_touches_the_live_loop"), report
    assert f"{_LOOP_REFUSAL}: open {marker}" in report, report
    assert _lines_naming(report, "test_writes_only_its_own_folder") == [], report
    assert not marker.exists()


def test_a_worker_that_writes_the_live_log_fails_by_name(tmp_path: Path) -> None:
    """A worker's test whose own process appends to the live log fails on that test's name."""
    state = _live_state(tmp_path)
    store = forms.log_dir(state) / STORE_FILENAME
    done = _run_child(
        tmp_path,
        state,
        {
            "test_clean.py": _CLEAN,
            "test_log.py": _WRITES_THE_LOG.replace("__STORE__", str(store)),
        },
    )
    report = done.stdout + done.stderr
    assert done.returncode != 0, report
    test = "test_log.py::test_writes_the_live_log"
    assert _lines_naming(report, test), report
    # The test's own Python child carries the write guard, so the append is
    # refused at the write and never reaches the live log (issue #4866).
    assert f"{test} may not change the operator's dev-org folders from a child process" in report, report
    assert not store.exists() or "leak" not in store.read_text(encoding="utf-8")


def test_two_workers_that_keep_to_their_own_folders_pass(tmp_path: Path) -> None:
    """Two workers whose tests write only their temporary folders leave the run green."""
    state = _live_state(tmp_path)
    done = _run_child(
        tmp_path,
        state,
        {"test_clean.py": _CLEAN, "test_clean_too.py": _CLEAN},
    )
    report = done.stdout + done.stderr
    assert done.returncode == 0, report
    assert "2 passed" in report, report
