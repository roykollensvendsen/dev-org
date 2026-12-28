"""A test run stops when it imports dev_org from outside its own checkout (issue #5503).

On PR #5496 a pytest from another checkout's environment imported that
checkout's ``dev_org``, and two broken tests passed locally. The suite's
``_own_source_guard`` plugin now refuses such a run before any test.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import _own_source_guard
from _nested_run import plain_env

TESTS = Path(__file__).resolve().parent


def test_the_guard_accepts_dev_org_from_the_checkouts_own_source() -> None:
    own = _own_source_guard.CHECKOUT / "src" / "dev_org" / "__init__.py"
    assert _own_source_guard.foreign_source(str(own), _own_source_guard.CHECKOUT) is None


def test_the_guard_names_both_folders_for_a_foreign_dev_org(tmp_path: Path) -> None:
    foreign = tmp_path / "other" / "src" / "dev_org" / "__init__.py"
    problem = _own_source_guard.foreign_source(str(foreign), _own_source_guard.CHECKOUT)
    assert problem is not None
    assert str(foreign.parent.resolve()) in problem
    assert str((_own_source_guard.CHECKOUT / "src").resolve()) in problem


def test_a_run_that_imports_another_checkouts_dev_org_stops_before_any_test(tmp_path: Path) -> None:
    other = tmp_path / "other" / "src" / "dev_org"
    other.mkdir(parents=True)
    (other / "__init__.py").write_text('"""Another checkout\'s dev_org."""\n')
    (tmp_path / "test_never_runs.py").write_text("def test_never_runs() -> None:\n    pass\n")
    env = plain_env({**os.environ, "PYTHONPATH": os.pathsep.join((str(TESTS), str(other.parent)))})
    plugins = ("-p", "no:cacheprovider", "-p", "no:randomly", "-p", "_own_source_guard")
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "--noconftest", *plugins, str(tmp_path)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    output = done.stdout + done.stderr
    assert done.returncode == 4, output
    assert str(other.resolve()) in output
    assert "test_never_runs" not in done.stdout
