"""The log store's password never lives in dev-org's source (t-GH-270, epic #198).

The repository is public, so the durable store's connection string -- password
included -- must not be written in the source. It is read from a mode 600 file
in dev-org's settings folder instead (the place :mod:`dev_org.state.forms`
names); an explicit ``DEVORG_PG_DSN`` (what CI and the durable-store tests set)
bypasses the file entirely. These tests prove the guard:

- a regression scan refuses a password-bearing connection string if one comes
  back in ``src/`` (AC1);
- the resolver reads the connection string from the mode 600 file (AC1), and
  refuses a file a stranger can read with the same advice (AC2);
- with no connection string set, the store stays down and ``doctor`` names the
  missing file and the exact command that writes it (AC1, AC2).

The tests that need a database take their connection string from the
environment, via the ``pg_test_dsn`` fixture; nothing here needs one.
"""

from __future__ import annotations

import pathlib
from typing import TYPE_CHECKING

from dev_org import service
from dev_org.commands import doctor as doctor_module
from dev_org.state import forms

if TYPE_CHECKING:
    import pytest

#: The repository's source tree: where a leaked connection string would live.
SRC = pathlib.Path(__file__).resolve().parents[1] / "src"

#: A mode 600 file makes this a usable connection string.
_SOME_DSN = "host=localhost port=5432 dbname=devorg user=postgres connect_timeout=1"

#: ``DEVORG_PG_DSN`` wins over the settings file; the durable-store tests set it.
_DSN_ENV = "DEVORG_PG_DSN"


def _no_env_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop the environment DSN so the resolver looks at the settings file."""
    monkeypatch.delenv(_DSN_ENV, raising=False)


def _store_dsn_file(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> pathlib.Path:
    """Point dev-org's settings folder at a throwaway one and return the file."""
    config = tmp_path / "config"
    config.mkdir(parents=True)
    monkeypatch.setenv(forms.CONFIG_DIR_ENV, str(config))
    return config / "store.dsn"


# ---------------------------------------------------------------------------
# AC1: no connection string with a password is left in src/, and a test fails
# if one comes back
# ---------------------------------------------------------------------------


def test_no_connection_string_password_lives_in_source() -> None:
    """A password-bearing connection string must never reappear in src/.

    A hard-coded store DSN carries a default password everyone can read; the
    whole point of t-GH-270 is that none is left. Every ``.py`` under ``src/``
    is scanned for a ``password=`` inside a connection-string literal (any
    assignment of a string that also names a database). This is the regression
    that turns a leaked default back into a red test.
    """
    leaked: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            # A connection string names a database and carries a password in
            # the same literal; that is exactly the default that must not be
            # written in the source. (A docstring about a password says neither
            # "dbname=" nor forms a DSN, so it is not flagged.)
            if "password=" in line and "dbname=" in line:
                leaked.append(f"{path.relative_to(SRC)}:{lineno}")
    assert not leaked, "a connection string with a password is written in src/:\n" + "\n".join(leaked)


# ---------------------------------------------------------------------------
# AC1: the connection string comes from a mode 600 file in the settings folder
# ---------------------------------------------------------------------------


def test_resolver_reads_the_mode_600_settings_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A mode 600 file supplies the connection string when the env does not."""
    _no_env_dsn(monkeypatch)
    path = _store_dsn_file(monkeypatch, tmp_path)
    path.write_text(_SOME_DSN + "\n", encoding="utf-8")
    path.chmod(0o600)
    info = service._store_dsn()  # noqa: SLF001 - the resolver under test
    assert info.dsn == _SOME_DSN
    assert info.reason is None


def test_resolver_prefers_the_environment_dsn(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """An explicit DEVORG_PG_DSN wins over the file (CI and the tests set it)."""
    path = _store_dsn_file(monkeypatch, tmp_path)
    path.write_text(_SOME_DSN + "\n", encoding="utf-8")
    path.chmod(0o600)
    monkeypatch.setenv(_DSN_ENV, "host=localhost port=1 dbname=ci user=ci")
    info = service._store_dsn()  # noqa: SLF001 - the resolver under test
    assert info.dsn == "host=localhost port=1 dbname=ci user=ci"


# ---------------------------------------------------------------------------
# AC2: a file a stranger can read is refused with the same advice
# ---------------------------------------------------------------------------


def test_resolver_refuses_a_file_readable_by_others(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A settings file any other user can read is refused, never used."""
    _no_env_dsn(monkeypatch)
    path = _store_dsn_file(monkeypatch, tmp_path)
    world_readable = "host=localhost port=5432 dbname=devorg user=postgres password=secret\n"
    path.write_text(world_readable, encoding="utf-8")
    path.chmod(0o644)
    info = service._store_dsn()  # noqa: SLF001 - the resolver under test
    assert info.dsn is None
    assert path.name in (info.reason or "")
    assert "readable by others" in (info.reason or "")


# ---------------------------------------------------------------------------
# AC2: with no connection string, the store stays down and doctor names the
# missing file and the exact command that writes it
# ---------------------------------------------------------------------------


def test_store_is_down_without_a_connection_string(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """With neither env nor file set, the durable store is not built (LOG DOWN)."""
    _no_env_dsn(monkeypatch)
    _store_dsn_file(monkeypatch, tmp_path)  # the folder exists, the file does not
    assert service._store_dsn().dsn is None  # noqa: SLF001 - the resolver under test
    # The store helper answers None (down), never a default password connection.
    assert service._durable_store() is None  # noqa: SLF001 - the seam under test


def test_doctor_names_the_missing_file_and_the_write_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """Doctor's log check names the file and prints the command that writes it."""
    _no_env_dsn(monkeypatch)
    path = _store_dsn_file(monkeypatch, tmp_path)
    # The store is down and no connection string is usable.
    monkeypatch.setattr(service, "_durable_store", lambda **_: None)
    row = doctor_module._check_log()  # noqa: SLF001 - the seam under test
    assert row.state == "MISSING"
    assert path.name in row.found
    assert "store.dsn" in row.command
    assert "chmod 600" in row.command


def test_doctor_names_the_file_when_it_is_readable_by_others(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A world-readable connection file is refused with the same advice."""
    _no_env_dsn(monkeypatch)
    path = _store_dsn_file(monkeypatch, tmp_path)
    world_readable = "host=localhost port=5432 dbname=devorg user=postgres password=secret\n"
    path.write_text(world_readable, encoding="utf-8")
    path.chmod(0o644)
    monkeypatch.setattr(service, "_durable_store", lambda **_: None)
    row = doctor_module._check_log()  # noqa: SLF001 - the seam under test
    assert row.state == "MISSING"
    assert "readable by others" in row.found
    assert "chmod 600" in row.command
