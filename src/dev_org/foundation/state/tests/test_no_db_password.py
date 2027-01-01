"""No database password in dev-org's source (issue #270).

The repository is public, so the log store's connection string lives in a
mode 600 file in the settings folder, never in ``src/``. Without that file the
hub has no connection string, the log store shows as down, and ``dev-org
doctor`` names the file and the exact command that writes it. The scan that
keeps a password out of the source, the tests and the scripts is in
``tests/test_no_store_password_in_source.py`` (LOG-R30).
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.entries.commands import doctor
from dev_org.foundation.state import forms
from dev_org.foundation.support import profile
from dev_org.service.loop import service

if TYPE_CHECKING:
    from pathlib import Path

#: The line the owner-only file holds in these tests.
_FILE_DSN = "host=localhost dbname=devorg user=u password=secret"  # fixture-password: made up


#: The private checks are reached by name, as the conftest reaches its paths.
_CHECK_LOG = "_check_log"
_DURABLE_STORE = "_durable_store"


def _log_row() -> doctor.Row:
    return getattr(doctor, _CHECK_LOG)()


def _write(path: Path, text: str, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)


def test_the_connection_string_is_read_from_the_owner_only_file(monkeypatch) -> None:
    """With no DEVORG_PG_DSN, the hub reads the mode 600 file in the settings folder."""
    monkeypatch.delenv("DEVORG_PG_DSN", raising=False)
    _write(forms.store_dsn_path(), f"{_FILE_DSN}\n", 0o600)
    assert forms.store_dsn_path().parent == forms.config_dir()
    assert profile.hub_dsn() == _FILE_DSN
    assert profile.store_dsn_problem() is None


def test_an_explicit_dsn_wins_over_the_file(monkeypatch) -> None:
    monkeypatch.setenv("DEVORG_PG_DSN", "host=elsewhere dbname=d")
    assert profile.hub_dsn() == "host=elsewhere dbname=d"


def test_a_missing_file_leaves_the_log_down_and_doctor_names_the_fix(monkeypatch) -> None:
    """No file: no store, and doctor names the file and the command that writes it."""
    monkeypatch.delenv("DEVORG_PG_DSN", raising=False)
    monkeypatch.delenv("DEVORG_NODE_TOKEN", raising=False)
    monkeypatch.delenv("DEVORG_SESSION_TOKEN", raising=False)
    path = forms.store_dsn_path()
    assert not path.exists()
    assert profile.hub_dsn() is None
    assert getattr(service, _DURABLE_STORE)(read_only=True) is None
    row = _log_row()
    assert row.state == "MISSING"
    assert str(path) in row.found
    assert row.command == profile.store_dsn_command()
    assert str(path) in row.command
    assert "umask 077" in row.command
    with pytest.raises(profile.ProfileError, match="missing"):
        profile.require_hub_dsn()


def test_a_file_others_can_read_is_refused_with_the_same_advice(monkeypatch) -> None:
    monkeypatch.delenv("DEVORG_PG_DSN", raising=False)
    path = forms.store_dsn_path()
    _write(path, f"{_FILE_DSN}\n", 0o644)
    assert profile.hub_dsn() is None
    problem = profile.store_dsn_problem()
    assert problem is not None
    assert "mode 600" in problem
    row = _log_row()
    assert row.command == profile.store_dsn_command()


def test_the_written_command_makes_a_file_the_hub_accepts(monkeypatch) -> None:
    """The advised command, run as printed, writes an owner-only file the hub reads."""
    monkeypatch.delenv("DEVORG_PG_DSN", raising=False)
    subprocess.run(["sh", "-c", profile.store_dsn_command()], check=True)
    assert forms.store_dsn_path().stat().st_mode & 0o777 == 0o600
    assert profile.hub_dsn() == profile.STORE_DSN_EXAMPLE
