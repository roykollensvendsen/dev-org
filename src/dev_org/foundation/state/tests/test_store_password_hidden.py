"""A log store that cannot be reached names no password (issue #5583, LOG-R30).

dev-org reads the log store's connection string from its environment. When
the store refuses it, neither the error printed on stderr nor a record in the
trace or the night watch's kept log may repeat the password; the host and the
database still show, so the reader sees what was refused. And no process
dev-org starts for the store gets the password in its arguments, only in its
environment.
"""

from __future__ import annotations

import argparse
import subprocess
from typing import TYPE_CHECKING

import psycopg
import pytest

from dev_org.entries.cli import cli_shell
from dev_org.entries.commands import backup as backup_command
from dev_org.foundation.state import forms
from dev_org.foundation.state.backup import BackupService
from dev_org.foundation.support.redaction import hide_password
from dev_org.service import settings
from dev_org.service.hosts import hub_store

if TYPE_CHECKING:
    from pathlib import Path

FAKE = "fake-pw-5583"
DSN = f"host=db.example port=5432 dbname=devorg user=postgres password={FAKE}"


def _shows_what_was_refused(text: str) -> None:
    """The text names the host and the database, and never the password."""
    assert FAKE not in text
    assert "db.example" in text
    assert "devorg" in text


def _repeating_tool(calls: list[tuple[list[str], dict[str, str]]]) -> object:
    """A stand-in for the database's tool that fails and repeats the connection string."""

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append((list(command), dict(kwargs["env"])))  # type: ignore[call-overload]
        said = f'pg_dump: error: connection to server at "db.example" failed for "{DSN}"'
        return subprocess.CompletedProcess(command, 1, stdout="", stderr=said)

    return run


@pytest.fixture
def hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A hub whose store connection string holds a fake password; returns the config folder."""
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setenv("DEVORG_PG_DSN", DSN)
    monkeypatch.setattr(settings, "CONFIG_DIR", config)
    monkeypatch.setattr(forms, "state_dir", lambda: tmp_path / "state")
    monkeypatch.setattr(backup_command, "hub_credentialed", lambda: True)
    monkeypatch.setattr(backup_command, "BackupService", lambda: BackupService(dump_bin="pg_dump"))
    return config


@pytest.mark.parametrize(
    "dsn",
    [
        DSN,
        f"host=db.example dbname=devorg password='{FAKE}'",
        f"postgresql://postgres:{FAKE}@db.example/devorg",
    ],
)
def test_the_password_is_masked_and_the_host_and_database_stay(dsn: str) -> None:
    """Every spelling of a connection string loses its password and keeps the rest."""
    _shows_what_was_refused(hide_password(f"could not connect with {dsn}", dsn))
    _shows_what_was_refused(hide_password(f"could not connect with {dsn}"))


def test_a_refused_backup_names_no_password_on_stderr_in_the_trace_or_the_kept_log(
    hub: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The store refuses the backup's connection; nothing dev-org writes repeats the password."""
    calls: list[tuple[list[str], dict[str, str]]] = []
    monkeypatch.setattr("dev_org.foundation.state.backup.subprocess.run", _repeating_tool(calls))

    code = cli_shell.run(backup_command.backup, argparse.Namespace())

    assert code == cli_shell.Exit.FAILED
    _shows_what_was_refused(capsys.readouterr().err)
    _shows_what_was_refused((hub / "follow.jsonl").read_text(encoding="utf-8"))
    _shows_what_was_refused((hub / "night-watch.log").read_text(encoding="utf-8"))


def test_a_refused_store_connection_names_no_password_on_stderr(
    hub: Path,  # noqa: ARG001 - the fixture's connection string is the point
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The database's refusal repeats the connection string; the printed error does not."""

    def refuse(dsn: str) -> object:
        message = f'invalid connection "{dsn}"'
        raise psycopg.OperationalError(message)

    monkeypatch.setattr(psycopg, "connect", refuse)

    code = cli_shell.run(lambda _args: int(bool(hub_store.connect(DSN))), argparse.Namespace())

    assert code == cli_shell.Exit.UNREACHABLE
    _shows_what_was_refused(capsys.readouterr().err)


def _arguments_hold_no_password(command: list[str]) -> None:
    """No argument of the call names the password, in any form."""
    for argument in command:
        assert FAKE not in argument
        assert "password=" not in argument


def test_the_backup_tool_gets_the_password_in_its_environment_never_its_arguments(
    hub: Path,  # noqa: ARG001 - the fixture's connection string is the point
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Without a password file the tool reads ``PGPASSWORD``; its arguments hold no password."""
    calls: list[tuple[list[str], dict[str, str]]] = []
    monkeypatch.setattr("dev_org.foundation.state.backup.subprocess.run", _repeating_tool(calls))

    with pytest.raises(Exception, match="pg_dump failed"):
        BackupService(dump_bin="pg_dump").backup(dsn=DSN, path=tmp_path / "x.dump")

    command, env = calls[-1]
    _arguments_hold_no_password(command)
    assert env["PGPASSWORD"] == FAKE
    assert "db.example" in " ".join(command)


def test_a_docker_runner_names_the_password_variable_but_never_its_value(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A docker exec runner is told the variable's name; docker reads the value from its environment."""
    calls: list[tuple[list[str], dict[str, str]]] = []
    monkeypatch.setattr("dev_org.foundation.state.backup.subprocess.run", _repeating_tool(calls))

    with pytest.raises(Exception, match="pg_dump failed"):
        BackupService(runner=["docker", "exec", "store"]).backup(dsn=DSN, path=tmp_path / "x.dump")

    command, env = calls[-1]
    _arguments_hold_no_password(command)
    assert command[:5] == ["docker", "exec", "-e", "PGPASSWORD", "store"]
    assert env["PGPASSWORD"] == FAKE
