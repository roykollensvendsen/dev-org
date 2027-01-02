"""The keeper's login service brings the loop back after a hub restart (DEL-R17, issue #6770)."""

from __future__ import annotations

import pathlib
import shlex
import subprocess
import sys

import pytest

from dev_org.core.board.loop import loop_lock
from dev_org.foundation.state import forms
from dev_org.service.loop.loop_control import install_copy, keeper, keeper_unit

INSTALLED = pathlib.Path("/home/op/.local/share/uv/tools/dev-org/bin/python")


@pytest.fixture
def home(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """A temporary home whose own folders the service and the keeper use."""
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", forms.STATE_DIR_ENV, forms.CONFIG_DIR_ENV):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def _exec_start(path: pathlib.Path) -> list[str]:
    """The command the service file runs, split as systemd splits it."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return shlex.split(next(line for line in lines if line.startswith("ExecStart="))[len("ExecStart=") :])


def _dead_pid() -> int:
    """The process id of a child that has already ended, as after a reboot."""
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


def _boot(starts: list[float]) -> keeper.KeeperParts:
    """The keeper's real lock and marker, with a fake clock and a fake start.

    The fake start notes the time and writes a live lock, as a started loop does.
    """
    clock = [0.0]

    def sleep(seconds: float) -> None:
        clock[0] += seconds

    def start() -> None:
        starts.append(clock[0])
        loop_lock.write("1.0.0", root=forms.state_dir())

    return keeper.KeeperParts(start=start, sleep=sleep)


def test_the_service_is_written_once_and_again_only_when_changed(home: pathlib.Path) -> None:
    """The first call writes and enables the service; the same text is left alone, a new one rewritten."""
    path = keeper_unit.ensure_service(python=INSTALLED)
    assert path == home / ".config" / "systemd" / "user" / keeper_unit.SERVICE_NAME
    link = path.parent / "default.target.wants" / keeper_unit.SERVICE_NAME
    assert link.resolve() == path
    assert not keeper_unit.write_if_changed(path, keeper_unit.unit_text(INSTALLED))
    moved = pathlib.Path("/opt/dev-org/bin/python")
    assert keeper_unit.write_if_changed(path, keeper_unit.unit_text(moved))
    keeper_unit.ensure_service(python=INSTALLED)
    assert _exec_start(path)[0] == str(INSTALLED)


@pytest.mark.usefixtures("home")
def test_a_hub_restart_starts_the_loop_once_within_60_seconds() -> None:
    """After a boot the service runs ``dev-org keep``, which starts a loop lost in the restart once."""
    path = keeper_unit.ensure_service(python=INSTALLED)
    assert path is not None
    assert _exec_start(path)[1:] == ["-m", "dev_org.cli", "keep"]
    loop_lock.write("1.0.0", root=forms.state_dir(), pid=_dead_pid())
    starts: list[float] = []
    assert keeper.keep(_boot(starts), rounds=4) == 1
    assert starts[0] <= keeper.RESTART_WITHIN_S


@pytest.mark.usefixtures("home")
def test_a_stop_marker_holds_the_loop_down_after_a_restart() -> None:
    """A stop request in place when the hub restarts makes the service's keeper start nothing."""
    keeper_unit.ensure_service(python=INSTALLED)
    loop_lock.write("1.0.0", root=forms.state_dir(), pid=_dead_pid())
    forms.loop_stop_path().write_text('{"by": "dev-org stop"}\n', encoding="utf-8")
    starts: list[float] = []
    assert keeper.keep(_boot(starts), rounds=4) == 0
    assert starts == []


@pytest.mark.usefixtures("home")
def test_the_service_names_the_installed_program_never_a_checkout() -> None:
    """An installed copy names its own Python; this test's checkout writes no service at all."""
    installed = pathlib.Path("/home/op/.local/share/uv/tools/dev-org/lib/python3.14/site-packages/dev_org")
    assert keeper_unit.installed_python(installed) == pathlib.Path(sys.executable)
    assert keeper_unit.installed_python(pathlib.Path("/src/dev-org/src/dev_org")) is None
    assert install_copy.install_facts()["install_kind"] == "checkout"
    assert keeper_unit.installed_python() is None
    assert keeper_unit.ensure_service() is None
    assert not keeper_unit.service_path().exists()


def _no_child(*args: object, **kwargs: object) -> None:
    """Stands in for ``subprocess.Popen``: any child is a failure (CLI-R26)."""
    del kwargs
    pytest.fail(f"the installed check started a process: {args}")


def test_the_installed_check_runs_no_child_process(
    monkeypatch: pytest.MonkeyPatch, home: pathlib.Path
) -> None:
    """Whether the copy is installed is read from its path alone, so ``dev-org start`` starts nothing."""
    monkeypatch.setattr(subprocess, "Popen", _no_child)
    site = pathlib.Path("/usr/lib/python3/dist-packages/dev_org")
    monkeypatch.setattr(install_copy, "PACKAGE_DIR", site)
    assert keeper_unit.runs_installed()
    path = keeper_unit.ensure_service()
    assert path == home / ".config" / "systemd" / "user" / keeper_unit.SERVICE_NAME
    assert _exec_start(path)[0] == sys.executable
    monkeypatch.setattr(install_copy, "PACKAGE_DIR", pathlib.Path("/src/dev-org/src/dev_org"))
    assert not keeper_unit.runs_installed()
