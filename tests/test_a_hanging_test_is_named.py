"""A test that hangs fails with its own name, inside the limit (issue #6072).

Each check runs a small stand-in suite in a pytest of its own, with a copy of
the repository's root ``conftest.py`` beside it and a limit of seconds
instead of CI's five minutes.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import signal
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parents[1]

_HANGING_SUITE = """
import time

def test_quick():
    time.sleep(0.1)

def test_stand_in_that_hangs():
    open(__file__ + ".hanging", "w").close()
    while True:
        try:
            time.sleep(60)
        except Exception:
            pass
"""


def _stand_in_suite(tmp_path: Path) -> list[str]:
    (tmp_path / "test_stand_in.py").write_text(_HANGING_SUITE)
    shutil.copy(ROOT / "conftest.py", tmp_path / "conftest.py")
    return [
        sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-p", "no:randomly",
        "--durations=10", "--rootdir", str(tmp_path), "--confcutdir", str(tmp_path), "-c", os.devnull,
        str(tmp_path),
    ]  # fmt: skip


def _environment(limit: str) -> dict[str, str]:
    return {**os.environ, "DEVORG_TEST_TIMEOUT": limit}


def test_a_hanging_test_fails_with_its_name_and_stack_inside_the_limit(tmp_path: Path) -> None:
    started = time.monotonic()
    command = _stand_in_suite(tmp_path)
    done = subprocess.run(
        command, check=False, cwd=ROOT, env=_environment("2"), capture_output=True, text=True, timeout=60
    )
    took = time.monotonic() - started
    assert done.returncode == 1, done.stdout + done.stderr
    assert "test_stand_in.py::test_stand_in_that_hangs ran longer than 2 s" in done.stdout, done.stdout
    assert "(most recent call first)" in done.stdout
    assert "in test_stand_in_that_hangs" in done.stdout
    assert "1 failed, 1 passed" in done.stdout
    assert took < 30


def test_the_slowest_tests_are_named_when_the_run_is_cancelled(tmp_path: Path) -> None:
    run = subprocess.Popen(
        _stand_in_suite(tmp_path), cwd=ROOT, env=_environment("0"), stdout=subprocess.PIPE, text=True
    )
    hanging = tmp_path / "test_stand_in.py.hanging"
    deadline = time.monotonic() + 60
    while not hanging.exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    run.send_signal(signal.SIGTERM)
    out, _ = run.communicate(timeout=30)
    assert "slowest 10 durations" in out, out
    assert "test_stand_in.py::test_quick" in out


def test_ci_has_a_limit_and_prints_the_slowest_ten(monkeypatch: pytest.MonkeyPatch) -> None:
    spec = importlib.util.spec_from_file_location("root_conftest", ROOT / "conftest.py")
    assert spec is not None
    assert spec.loader is not None
    root_conftest = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(root_conftest)
    monkeypatch.delenv("DEVORG_TEST_TIMEOUT", raising=False)
    monkeypatch.setenv("CI", "true")
    assert root_conftest.timeout_s() == 300.0
    options = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["pytest"]["ini_options"]
    assert "--durations=10" in options["addopts"]
