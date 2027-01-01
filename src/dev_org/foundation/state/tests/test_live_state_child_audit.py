"""A test's Python child that writes the operator's folders fails the test by name (issue #4894).

DEL-R38 keeps tests out of the operator's live state. The guard each Python
child carries refuses the write and logs it with the child's command line, and
the suite fails the test that started the child even when it ignored the
child's failure. Each proof runs a small child pytest whose home, state and
temporary folders are stand-ins in this test's own temporary folder.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from _nested_run import plain_env

from dev_org.foundation.state import forms

#: The repository root (it holds ``conftest``) and the shared tests folder (it holds its helpers),
#: both put on the child's import path so it loads ``conftest``.
_ROOT = Path(__file__).resolve().parents[5]
_TESTS = _ROOT / "tests"

#: A child test that starts a Python child writing ``__TARGET__`` and ignores its failure.
_STARTS_A_WRITER = """
import subprocess, sys
def test_starts_a_writer():
    line = "open('__TARGET__', 'w').write('x')"
    subprocess.run([sys.executable, '-c', line], check=False, capture_output=True)
"""

#: A child test whose own process writes ``__TARGET__`` and hides the refusal.
_WRITES_ITSELF = """
import contextlib, pathlib
def test_writes_itself():
    with contextlib.suppress(OSError):
        pathlib.Path('__TARGET__').write_text('x', encoding='utf-8')
"""

#: A child test that starts a Python child writing only the test's own folder.
_STARTS_A_CLEAN_CHILD = """
import subprocess, sys
def test_starts_a_clean_child(tmp_path):
    line = f"open({str(tmp_path / 'note.txt')!r}, 'w').write('mine')"
    subprocess.run([sys.executable, '-c', line], check=True)
    assert (tmp_path / 'note.txt').read_text() == 'mine'
"""


class Run:
    """A finished child pytest and the folders it ran in."""

    def __init__(self, root: Path, tests: dict[str, str]) -> None:
        self.state = root / "live-state"
        self.state.mkdir(parents=True)
        self.tmp = root / "nested-tmp"
        self.tmp.mkdir()
        self.target = self.state / "keys"
        suite = root / "child-suite"
        suite.mkdir()
        for name, source in tests.items():
            text = source.replace("__TARGET__", str(self.target))
            (suite / name).write_text("from __future__ import annotations\n" + text, encoding="utf-8")
        plugins = ("-p", "no:cacheprovider", "-p", "no:randomly", "-p", "conftest")
        done = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-rfE", *plugins, "--rootdir", str(suite), str(suite)],
            cwd=suite,
            env=self._env(root),
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        self.code = done.returncode
        self.report = done.stdout + done.stderr

    def _env(self, root: Path) -> dict[str, str]:
        """An environment whose home, state and temporary folders all lie in ``root``."""
        env = {k: v for k, v in plain_env().items() if not k.startswith(("XDG_", "DEVORG_"))}
        home = root / "home"
        home.mkdir()
        path = os.pathsep.join(p for p in (str(_ROOT), str(_TESTS), env.get("PYTHONPATH", "")) if p)
        own = {"HOME": str(home), forms.STATE_DIR_ENV: str(self.state), "TMPDIR": str(self.tmp)}
        return {**env, **own, "PYTHONPATH": path}


@pytest.fixture(scope="module")
def writing_run(tmp_path_factory: pytest.TempPathFactory) -> Run:
    """A child run with one test whose Python child writes the stand-in live state."""
    tests = {"test_child.py": _STARTS_A_WRITER, "test_self.py": _WRITES_ITSELF}
    return Run(tmp_path_factory.mktemp("writing"), tests)


def test_a_test_whose_python_child_writes_a_dev_org_folder_fails_naming_command_and_path(
    writing_run: Run,
) -> None:
    """The test fails though it ignored its child's failure, and names the child and the path."""
    assert writing_run.code != 0, writing_run.report
    failed = [
        line
        for line in writing_run.report.splitlines()
        if line.startswith(("FAILED", "ERROR")) and "test_child.py::test_starts_a_writer" in line
    ]
    assert failed, writing_run.report
    assert f"open {writing_run.target} by child `{sys.executable} -c open(" in writing_run.report
    assert not writing_run.target.exists()


def test_a_python_child_writing_only_its_own_folder_passes_and_leaves_no_report(tmp_path: Path) -> None:
    """A child that keeps to the test's folders lets the test pass and logs nothing."""
    run = Run(tmp_path, {"test_clean.py": _STARTS_A_CLEAN_CHILD})
    assert run.code == 0, run.report
    assert "1 passed" in run.report, run.report
    assert list(run.tmp.rglob("devorg-child-guard-*.log")) == []


def test_the_session_report_lists_a_child_write_with_its_test_beside_the_tests_own(
    writing_run: Run,
) -> None:
    """The summary names the child's write with its test and command, and the test process's own write."""
    child = (
        f"open  {writing_run.target}  (while test_child.py::test_starts_a_writer ran)  "
        f"[refused in a child process]  (child: `{sys.executable} -c open("
    )
    assert child in writing_run.report, writing_run.report
    assert f"{writing_run.target}  (while test_self.py::test_writes_itself ran)" in writing_run.report
