"""The git wrapper refuses a run aimed at the operator's live folders (DEL-R38, issue #5319)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import conftest
import git_runs
import live_state_writes
import pytest

TEST_NAME = "tests/test_x.py::writes_live"


def _env(tmp_path: Path, live: Path) -> dict[str, str]:
    """The wrapper's settings, with a stand-in live folder and the suite's own room allowed."""
    return {
        **os.environ,
        "DEVORG_CHILD_GUARD_FOLDERS": str(live),
        "DEVORG_CHILD_GUARD_ALLOWED": str(tmp_path / "suite"),
        "DEVORG_CHILD_GUARD_LOG": str(tmp_path / "guard.log"),
        "DEVORG_CHILD_GUARD_TEST": TEST_NAME,
        "DEVORG_GIT_SHIM_LOG": str(tmp_path / "runs.log"),
    }


def _git(tmp_path: Path, cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    live = tmp_path / "live"
    live.mkdir(exist_ok=True)
    env = _env(tmp_path, live)
    command = [str(git_runs.SHIM_DIR / "git"), *args]
    return subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, check=False)


@pytest.mark.parametrize(
    ("where", "args"),
    [
        ("live", ("init", "-q")),
        ("", ("-C", "live", "init", "-q")),
        ("", ("--git-dir=live/.git", "init", "-q")),
        ("", ("--git-dir", "live/new", "init", "-q")),
    ],
)
def test_git_aimed_at_a_live_folder_stops_before_it_starts(
    tmp_path: Path, where: str, args: tuple[str, ...]
) -> None:
    (tmp_path / "live").mkdir()
    done = _git(tmp_path, tmp_path / where, *args)
    assert done.returncode != 0
    assert TEST_NAME in done.stderr
    assert str(tmp_path / "live") in done.stderr
    assert list((tmp_path / "live").iterdir()) == []


def test_a_refused_git_run_is_marked_in_the_session_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live_state_writes, "_RECORDS", [])
    _git(tmp_path, tmp_path, "-C", "live", "status")
    live_state_writes.read_child_log(tmp_path / "guard.log")
    (record,) = live_state_writes.records()
    assert (record.event, record.path, record.test, record.child) == (
        "git",
        str(tmp_path / "live"),
        TEST_NAME,
        True,
    )
    line = next(line for line in live_state_writes.render().splitlines() if "git  " in line)
    assert TEST_NAME in line
    assert "git -C live status" in line


def test_git_in_the_tests_own_folders_runs_as_before(tmp_path: Path) -> None:
    (tmp_path / "suite").mkdir()
    (tmp_path / "live").mkdir()
    own = _git(tmp_path, tmp_path, "init", "-q", "repo")
    allowed = _git(tmp_path, tmp_path / "suite", "init", "-q")
    assert (own.returncode, allowed.returncode) == (0, 0)
    assert (tmp_path / "repo" / ".git").is_dir()
    assert (tmp_path / "suite" / ".git").is_dir()
    assert not (tmp_path / "guard.log").exists()


def test_an_allowed_room_outside_the_live_folder_does_not_exempt_it(tmp_path: Path) -> None:
    (tmp_path / "live").mkdir()
    env = {**_env(tmp_path, tmp_path / "live"), "DEVORG_CHILD_GUARD_ALLOWED": str(tmp_path)}
    command = [str(git_runs.SHIM_DIR / "git"), "init", "-q"]
    done = subprocess.run(
        command, cwd=tmp_path / "live", env=env, capture_output=True, text=True, check=False
    )
    assert done.returncode != 0


def test_git_on_the_suites_path_refuses_the_real_state_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEVORG_CHILD_GUARD_LOG", str(tmp_path / "guard.log"))
    target = str(Path(conftest.OPERATOR_FOLDERS[0]) / "no-such-folder-of-issue-5319")
    done = subprocess.run(["git", "-C", target, "status"], capture_output=True, text=True, check=False)
    assert done.returncode != 0
    assert "may not run git in the operator's dev-org folders" in done.stderr
    assert target in (tmp_path / "guard.log").read_text(encoding="utf-8")
