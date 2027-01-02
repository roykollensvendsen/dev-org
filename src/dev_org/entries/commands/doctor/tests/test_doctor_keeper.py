"""``dev-org doctor`` names a hub whose loop keeper will not start at boot (DEL-R17, DEL-R32).

Each test points the user's service folder at a temporary home, so nothing
reads or writes the operator's own systemd folder, and refuses every
process start, so the check is seen to run nothing.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.entries.commands import doctor
from dev_org.entries.commands.doctor import checks
from dev_org.entries.commands.status.tests import test_cli_show as story
from dev_org.service.loop.loop_control import keeper_unit

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _no_process(*_args: object, **_kwargs: object) -> None:
    """A process start the check must never make."""
    raise AssertionError("the keeper check started a process")


def _temporary_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the user's service folder into ``tmp_path`` and refuse any process; the folder."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(subprocess, "run", _no_process)
    monkeypatch.setattr(subprocess, "Popen", _no_process)
    return tmp_path / "config" / "systemd" / "user"


def _install(folder: Path) -> None:
    """Put the keeper's service file in place and enable it, as systemd records that."""
    wants = folder / "default.target.wants"
    wants.mkdir(parents=True)
    (folder / keeper_unit.UNIT_NAME).write_text("[Service]\nExecStart=dev-org keep\n")
    (wants / keeper_unit.UNIT_NAME).symlink_to(folder / keeper_unit.UNIT_NAME)


def _every_path(root: Path) -> list[Path]:
    """Every file and folder under ``root``, sorted, to see that nothing changed."""
    return sorted(root.rglob("*"))


def test_the_keeper_row_is_missing_without_a_service_file_and_ok_once_it_is_in_place(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    folder = _temporary_home(monkeypatch, tmp_path)
    missing = checks._check_keeper()
    assert (missing.name, missing.state) == ("keeper", "MISSING")
    assert missing.command == keeper_unit.INSTALL_COMMAND
    assert _every_path(tmp_path) == []

    _install(folder)
    before = _every_path(tmp_path)
    found = checks._check_keeper()
    assert (found.name, found.state) == ("keeper", "ok")
    assert _every_path(tmp_path) == before


def test_a_service_file_that_is_switched_off_is_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    folder = _temporary_home(monkeypatch, tmp_path)
    folder.mkdir(parents=True)
    (folder / keeper_unit.UNIT_NAME).write_text("[Service]\nExecStart=dev-org keep\n")
    row = checks._check_keeper()
    assert row.state == "MISSING"
    assert "switched off" in row.found
    assert row.command == keeper_unit.ENABLE_COMMAND


def test_doctor_prints_one_keeper_row_with_the_command_that_installs_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    story.hold_story(monkeypatch)
    _temporary_home(monkeypatch, tmp_path)
    monkeypatch.setattr(doctor, "_rows", lambda: [*story._rows(), checks._check_keeper()])
    code = cli.main(["doctor"])
    lines = capsys.readouterr().out.splitlines()
    assert code == 0, "a missing keeper stops no delivery, so it is not the exit code"
    assert lines[0].startswith(f"1 of {len(checks.CHECK_NAMES)} missing: keeper")
    assert len([line for line in lines if line.startswith("  keeper ")]) == 1
    assert f"  {keeper_unit.INSTALL_COMMAND}" in lines
    assert "keeper" in checks.CHECK_NAMES
