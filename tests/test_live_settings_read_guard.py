"""A test that reads the operator's own settings fails by name (DEL-R62, issue #6127).

The write guards of DEL-R38 refuse a change in dev-org's two folders, but a
read of ``~/.config/dev-org/config.toml`` or ``keys.env`` passed unseen: such a
test passed on the operator's machine, failed in CI, or picked up a real key.
These tests prove the read is caught in the operator's real config folder,
even when the suite runs with a borrowed home, that a test's own config
folder is left alone, and that the session report counts the reads.
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import conftest
import live_state_writes
import pytest
from _nested_run import plain_env

from dev_org.service.loop import service

#: Every test here names the operator's real config folder on purpose, to prove the guard catches it.
pytestmark = pytest.mark.real_home

#: The operator's real config folder, from the account rather than ``HOME``.
_REAL_CONFIG = Path(conftest.OPERATOR_HOME) / ".config" / "dev-org"

#: A child test that opens a file that cannot exist under the real folder, so no real key is read.
_READER = """
import pathlib, pytest
def test_reads_the_operators_settings():
    with pytest.raises(FileNotFoundError):
        open(pathlib.Path('__FILE__'), encoding='utf-8')
"""


def _run_child_suite(tmp_path: Path, missing: Path, *extra: str) -> str:
    """Run one child test that opens ``missing`` for reading, under the project's conftest; its output."""
    suite = tmp_path / "child-suite"
    suite.mkdir()
    child = suite / f"_settings_read_proof_{uuid.uuid4().hex}_tmp.py"
    child.write_text(_READER.replace("__FILE__", str(missing)), encoding="utf-8")
    tests = Path(__file__).resolve().parent
    path = os.pathsep.join(p for p in (str(tests.parent), str(tests), os.environ.get("PYTHONPATH", "")) if p)
    done = subprocess.run(
        [
            *(sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:randomly"),
            *("-p", "conftest", "--rootdir", str(suite), "--confcutdir", str(suite), *extra, str(child)),
        ],
        cwd=suite,
        env={**plain_env(), "PYTHONPATH": path, "HOME": str(tmp_path / "borrowed-home")},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode != 0, done.stdout + done.stderr
    return f"{child.name}::test_reads_the_operators_settings\n" + done.stdout + done.stderr


def test_a_read_of_the_real_config_folder_fails_naming_the_test_and_the_path(tmp_path: Path) -> None:
    """A child suite with a borrowed home still fails the test that opens a file in the real folder."""
    missing = _REAL_CONFIG / f"no-such-settings-{uuid.uuid4().hex}.toml"
    name, _, report = _run_child_suite(tmp_path, missing).partition("\n")
    assert f"{name} read the operator's own dev-org folders" in report, report
    assert str(missing) in report, report


def test_the_session_report_counts_the_read_beside_the_writes(tmp_path: Path) -> None:
    """The child suite's session report counts the one read and names its test and path."""
    missing = _REAL_CONFIG / f"no-such-keys-{uuid.uuid4().hex}.env"
    name, _, report = _run_child_suite(tmp_path, missing).partition("\n")
    assert f"{live_state_writes.READS_LINE}1" in report, report
    assert f"  - read  {missing}  (by {name})" in report, report


def test_a_read_in_a_parallel_worker_is_counted_in_the_controllers_report(tmp_path: Path) -> None:
    """CI runs the suite in parallel workers; the printed report still counts a worker's read."""
    missing = _REAL_CONFIG / f"no-such-config-{uuid.uuid4().hex}.toml"
    name, _, report = _run_child_suite(tmp_path, missing, "-n", "1").partition("\n")
    assert f"{live_state_writes.READS_LINE}1" in report, report
    assert f"  - read  {missing}  (by {name})" in report, report


def test_a_clean_session_says_there_were_no_reads() -> None:
    """With no read recorded, the report still has its count line, saying none."""
    live_state_writes.begin_session()
    lines = live_state_writes.session_report("kept line").splitlines()
    assert f"{live_state_writes.READS_LINE}0" in lines
    assert lines[-1].startswith(live_state_writes.UNEXPLAINED_LINE)


def test_reading_the_tests_own_config_folder_is_left_alone() -> None:
    """A test reads the settings in the config folder the suite gave it, and nothing is recorded."""
    own = service.CONFIG_DIR / "config.toml"
    own.write_text("merge = true\n", encoding="utf-8")
    assert own.read_text(encoding="utf-8") == "merge = true\n"
    assert conftest.OPERATOR_READS == []


def test_the_real_config_folder_is_guarded_whatever_home_says(monkeypatch: pytest.MonkeyPatch) -> None:
    """The account's own config folder is an operator folder even when ``HOME`` points elsewhere.

    The folders are fixed at import, so the check is that the account's folder is among them.
    Under ``dev-org check`` the account's home can be the checkout itself, which the suite owns.
    """
    monkeypatch.setenv("HOME", "/nonexistent-borrowed-home")
    assert os.path.realpath(_REAL_CONFIG) in conftest.OPERATOR_FOLDERS
