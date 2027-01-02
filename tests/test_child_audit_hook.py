"""A Python child of a test cannot write the operator's real dev-org folders (DEL-R38, issue #4872).

The suite puts ``tests/child_guard`` on ``PYTHONPATH`` and Python loads its
``sitecustomize.py`` at start, so each child carries the same refusal the test
process has. These tests start children with the environment the suite itself
set, not a stand-in, and only move the refusal log into the test's own folder,
so the expected refusal does not fail this test too.
"""

from __future__ import annotations

import os
import pwd
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

#: These tests name the operator's real config folder on purpose, to prove a
#: child cannot write it (issue #5168).
pytestmark = pytest.mark.real_home

#: The operator's real config folder, under the account's own home.
REAL_CONFIG = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".config" / "dev-org"


def _child_writes(target: Path, log: Path) -> subprocess.CompletedProcess[str]:
    """Run a Python child that writes ``target``, under the suite's own guard settings."""
    env = dict(os.environ, DEVORG_CHILD_GUARD_LOG=str(log))
    code = f"open({str(target)!r}, 'w').write('probe = 1')"
    return subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60, check=False
    )


def test_the_suite_puts_the_child_guard_on_the_python_path() -> None:
    """Every child inherits a ``PYTHONPATH`` whose guard folder holds a ``sitecustomize.py``."""
    parts = os.environ.get("PYTHONPATH", "").split(os.pathsep)
    guard = Path(__file__).resolve().parent / "child_guard"
    assert str(guard) in parts
    assert (guard / "sitecustomize.py").is_file()


def test_a_child_write_to_the_real_config_folder_is_refused(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    """The child stops before the file is made, and names the test and the file."""
    target = REAL_CONFIG / f"child-audit-probe-{uuid.uuid4().hex}.toml"
    log = tmp_path / "refused.log"
    done = _child_writes(target, log)
    assert done.returncode != 0
    assert "may not change the operator's dev-org folders from a child process" in done.stderr
    assert request.node.nodeid in done.stderr
    assert str(target) in done.stderr
    assert not target.exists()
    assert f"open\t{target}\t{request.node.nodeid}\t" in log.read_text(encoding="utf-8")


def test_a_child_that_writes_only_its_temporary_folder_runs_as_before(tmp_path: Path) -> None:
    """A write inside the test's own temporary folder goes through, and nothing is logged."""
    target = tmp_path / "own.toml"
    log = tmp_path / "refused.log"
    done = _child_writes(target, log)
    assert done.returncode == 0, done.stderr
    assert target.read_text(encoding="utf-8") == "probe = 1"
    assert not log.exists()
