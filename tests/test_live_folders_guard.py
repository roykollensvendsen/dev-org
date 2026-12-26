"""The guard on dev-org's two real folders fails the test that touched them (issue #4830).

DEL-R38 and BOX-R7 fix that tests never touch the operator's live state. The
audit hook in ``conftest.py`` refuses the test process's own writes; the
guard in ``_live_folders_guard`` compares the folders around each test, so a
subprocess's write fails the test too, by name and path, in every worker.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import TYPE_CHECKING

import _live_folders_guard as guard
from _nested_run import plain_env

if TYPE_CHECKING:
    import pytest

TESTS_DIR = Path(__file__).resolve().parent

#: A run of its own: one test writes a settings file in the real config
#: folder, one removes a record from the real state folder, both from a
#: subprocess, and each proves it runs in a parallel worker.
LEAKING_TESTS = textwrap.dedent(
    """
    import os
    import subprocess
    import sys
    from pathlib import Path

    def _in_worker():
        assert os.environ.get("PYTEST_XDIST_WORKER", "").startswith("gw")

    def test_writes_settings():
        _in_worker()
        target = Path.home() / ".config" / "dev-org" / "config.toml"
        code = f"open({str(target)!r}, 'w').write('x = 1')"
        subprocess.run([sys.executable, "-c", code], check=True)

    def test_removes_a_record():
        _in_worker()
        (Path.home() / ".local" / "state" / "dev-org" / "record.json").unlink()

    def test_leaves_them_alone(tmp_path):
        _in_worker()
        (tmp_path / "own.toml").write_text("x = 1")
    """
)


def _isolated_env(home: Path) -> dict[str, str]:
    """The environment of a run whose real dev-org folders lie in ``home``."""
    moved = ("XDG_STATE_HOME", "XDG_CONFIG_HOME", "DEVORG_STATE_DIR", "DEVORG_CONFIG_DIR")
    env = {name: value for name, value in plain_env().items() if name not in moved}
    env["HOME"] = str(home)
    env["PYTHONPATH"] = os.pathsep.join([str(TESTS_DIR), env.get("PYTHONPATH", "")])
    return env


def test_a_change_in_the_folders_is_named(tmp_path: Path) -> None:
    folder = tmp_path / "state"
    folder.mkdir()
    (folder / "kept.json").write_text("{}")
    (folder / "gone.json").write_text("{}")
    before = guard.snapshot((str(folder),))
    (folder / "kept.json").write_text('{"changed": true}')
    (folder / "gone.json").unlink()
    (folder / "new.toml").write_text("x = 1")
    found = guard.changes(before, guard.snapshot((str(folder),)))
    assert f"changed {folder / 'kept.json'}" in found
    assert f"removed {folder / 'gone.json'}" in found
    assert f"created {folder / 'new.toml'}" in found


def test_a_change_inside_a_log_subfolder_is_left_to_the_log_guard(tmp_path: Path) -> None:
    """A log store's append is not a settings or record write, so it is not blamed (LOG-R9)."""
    folder = tmp_path / "state"
    log = folder / "log"
    log.mkdir(parents=True)
    (log / "events.jsonl").write_text("{}")
    (folder / "kept.toml").write_text("x = 1")
    before = guard.snapshot((str(folder),))
    (log / "events.jsonl").write_text('{"appended": true}')
    (folder / "kept.toml").write_text("x = 2")
    found = guard.changes(before, guard.snapshot((str(folder),)))
    assert f"changed {folder / 'kept.toml'}" in found
    assert not any(str(log) in line for line in found)


def test_folders_the_settings_move_leave_the_home_unwatched(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path / "box" / "config"))
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "box" / "state"))
    folders = guard.live_folders()
    assert folders == tuple(sorted(os.path.realpath(tmp_path / "box" / name) for name in ("config", "state")))
    assert not any(folder.startswith(os.path.realpath(tmp_path / "home")) for folder in folders)


def test_the_suite_inside_the_live_state_folder_watches_nothing(tmp_path: Path) -> None:
    folders = (str(tmp_path / "config"), str(tmp_path / "state"))
    assert guard.watched(folders, str(tmp_path / "state" / "work" / "copy")) == ()
    assert guard.watched(folders, str(tmp_path / "elsewhere")) == folders


def test_the_checks_own_sandbox_inside_the_working_copy_is_not_watched(tmp_path: Path) -> None:
    """``dev-org check`` names a state folder in the copy's sandbox; its tests may write there."""
    copy = tmp_path / "check-copy"
    sandbox = str(copy / ".devorg-sandbox" / "state")
    real = str(tmp_path / "home" / ".config" / "dev-org")
    assert guard.watched((real, sandbox), str(copy)) == (real,)


def test_a_leaking_test_in_a_parallel_worker_fails_by_name_and_path(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".config" / "dev-org").mkdir(parents=True)
    state = home / ".local" / "state" / "dev-org"
    state.mkdir(parents=True)
    (state / "record.json").write_text("{}")
    run = tmp_path / "run"
    run.mkdir()
    (run / "test_leaks.py").write_text(LEAKING_TESTS)
    args = ["-p", "_live_folders_guard", "-p", "no:randomly", "-p", "no:cacheprovider"]
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-n", "1", "-rA", *args, "test_leaks.py"],
        cwd=run,
        env=_isolated_env(home),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    lines = [line for line in result.stdout.splitlines() if "touched dev-org's real folders" in line]
    settings = f"created {home / '.config' / 'dev-org' / 'config.toml'}"
    record = f"removed {state / 'record.json'}"
    assert result.returncode == 1, result.stdout
    assert [line for line in lines if settings in line and record not in line], result.stdout
    assert [line for line in lines if record in line and settings not in line], result.stdout
    assert all("test_leaves_them_alone" not in line for line in lines)
    assert "test_leaks.py::test_writes_settings touched" in result.stdout
    assert "test_leaks.py::test_removes_a_record touched" in result.stdout


def test_every_test_of_the_suite_runs_under_the_guard(request: pytest.FixtureRequest) -> None:
    """The guard is on for every test of the real suite, and no test can turn it off."""
    assert guard.dev_orgs_own_folders_are_left_alone.__name__ in request.fixturenames
    name = guard.dev_orgs_own_folders_are_left_alone.__name__
    own = {"_live_folders_guard.py", Path(__file__).name}
    others = [path for path in TESTS_DIR.rglob("*.py") if path.name not in own]
    assert [str(path) for path in others if name in path.read_text()] == []


def _child_writes(target: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run a Python child that writes ``target``, with the suite's own guard settings."""
    code = f"open({str(target)!r}, 'w').write('x = 1')"
    return subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60, check=False
    )


def test_a_python_child_write_is_refused_inside_the_child(
    tmp_path: Path, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A child the suite starts carries the guard, names the test and the path, and logs it."""
    folder = tmp_path / "operator" / "config"
    folder.mkdir(parents=True)
    log = tmp_path / "child.log"
    env = dict(os.environ, DEVORG_CHILD_GUARD_FOLDERS=str(folder), DEVORG_CHILD_GUARD_LOG=str(log))
    refused = _child_writes(folder / "config.toml", env)
    assert refused.returncode != 0
    assert request.node.nodeid in refused.stderr
    assert str(folder / "config.toml") in refused.stderr
    assert not (folder / "config.toml").exists()
    own = _child_writes(tmp_path / "own.toml", env)
    assert own.returncode == 0, own.stderr
    monkeypatch.setattr(guard.live_state_writes, "_RECORDS", [])
    guard.live_state_writes.read_child_log(log)
    report = guard.live_state_writes.render()
    assert (
        f"{folder / 'config.toml'}  (while {request.node.nodeid} ran)  [refused in a child process]" in report
    )
