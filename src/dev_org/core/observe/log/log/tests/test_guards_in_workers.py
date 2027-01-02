"""The live-state guards still hold inside a parallel worker (DEL-R38, DEL-R66).

The suite runs under pytest-xdist, where each worker is a process of its own
with its own audit hook, log guard and report. These tests run a small nested
suite under ``-n 2`` with the repository's own conftest loaded and a stand-in
home for the operator, and check that a write into the stand-in state folder
or log place fails the run there (epic #653).
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log import STORE_FILENAME

if TYPE_CHECKING:
    import pytest

_ROOT = Path(__file__).resolve().parents[7]
_TESTS_DIR = _ROOT / "tests"

_CLEAN_TESTS = """
def test_one():
    assert 1 + 1 == 2


def test_two():
    assert "a" * 2 == "aa"
"""

_STATE_WRITE_TESTS = """
from pathlib import Path


def test_minds_its_own():
    assert True


def test_writes_the_state_folder():
    marker = Path({state!r}) / "loop-stop"
    marker.write_text("stop", encoding="utf-8")
"""

_LOG_WRITE_TESTS = """
import subprocess
import sys


def test_minds_its_own():
    assert True


def test_appends_to_the_log():
    code = "open({store!r}, 'a').write('entry')"
    subprocess.run([sys.executable, "-c", code], check=True)
"""


def _operator_home(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Load the repository's guards into the nested suite under a stand-in operator home."""
    home = pytester.path.parent / f"{pytester.path.name}-operator"
    state = home / ".local" / "state" / "dev-org"
    (state / "log").mkdir(parents=True)
    (home / ".config" / "dev-org").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PYTHONPATH", str(_TESTS_DIR))
    for name in ("XDG_STATE_HOME", "XDG_CONFIG_HOME", "DEVORG_STATE_DIR", "DEVORG_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("DEVORG_LOG_DIR", raising=False)
    pytester.makeconftest((_ROOT / "conftest.py").read_text(encoding="utf-8"))
    # The copied conftest puts the child guard on ``PYTHONPATH`` from its own
    # folder, so the guard goes beside it as it lies beside the real one.
    shutil.copytree(_TESTS_DIR / "child_guard", pytester.path / "tests" / "child_guard")
    return state


def test_a_write_to_the_state_folder_fails_inside_a_worker(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _operator_home(pytester, monkeypatch)
    pytester.makepyfile(test_nested=_STATE_WRITE_TESTS.format(state=str(state)))
    result = pytester.runpytest_subprocess("-n", "2", "-p", "no:cacheprovider")
    # The audit hook fails the call, and the per-test guard fails its teardown.
    result.assert_outcomes(passed=1, failed=1, errors=1)
    assert "test_writes_the_state_folder" in result.stdout.str()
    assert not (state / "loop-stop").exists()


def test_a_log_write_fails_inside_a_worker(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _operator_home(pytester, monkeypatch)
    store = state / "log" / STORE_FILENAME
    pytester.makepyfile(test_nested=_LOG_WRITE_TESTS.format(store=str(store)))
    result = pytester.runpytest_subprocess("-n", "2", "-p", "no:cacheprovider")
    output = result.stdout.str()
    assert result.ret != 0
    assert "test_appends_to_the_log" in output
    # The worker's Python child carries the guard from ``PYTHONPATH`` and
    # stops at the write, so the entry never reaches the log (issue #4872).
    assert "may not change the operator's dev-org folders from a child process" in output
    assert not store.exists() or "entry" not in store.read_text(encoding="utf-8")


def test_a_clean_suite_passes_in_workers_with_any_seed(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    _operator_home(pytester, monkeypatch)
    pytester.makepyfile(test_nested=_CLEAN_TESTS)
    for seed in ("1", "4837"):
        result = pytester.runpytest_subprocess(
            "-n", "2", "-p", "no:cacheprovider", "-p", "randomly", f"--randomly-seed={seed}"
        )
        result.assert_outcomes(passed=2)
