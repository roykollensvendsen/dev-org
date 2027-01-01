"""The PostgreSQL test isolation guard (t-GH-166).

Verification must never be able to destroy operational history. This file
pins the mechanism the five PostgreSQL test modules rely on:

- destructive setup (TRUNCATE / DROP) refuses the operational database by
  name — a test pointed at ``devorg`` fails loudly instead of wiping it;
- the disposable database provisioned for a run is never the operational one;
- none of the five PostgreSQL test modules falls back to the operational
  database (a hard-coded ``dbname=devorg`` default) in its test fixture, so a
  future edit cannot silently reintroduce the loss the finding described.

The first two are behavioral and need a PostgreSQL; the last is a
source-level scan that runs everywhere, so the regression is caught even in a
local environment with no database.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
from types import SimpleNamespace

import _pg
import psycopg
import pytest

#: The five modules the operator-insight review found defaulting to the
#: operational database. They now all provision their owns, but a source scan
#: keeps a stray ``dbname=devorg`` default out of their connection setup.
PG_MODULES = (
    "src/dev_org/foundation/state/tests/test_pg_store.py",
    "tests/test_restart_recovery.py",
    "src/dev_org/foundation/state/tests/test_backup.py",
    "src/dev_org/service/journal/follow/tests/test_follow_stream.py",
    "tests/test_a77_rest_mcp_equivalence.py",
)

ROOT = pathlib.Path(__file__).parent.parent

#: A server nobody listens on, so provisioning fails.
_UNREACHABLE = "host=127.0.0.1 port=1 dbname=devorg user=x password=x"  # fixture-password: made up


def test_destructive_setup_refuses_the_operational_database() -> None:
    """A TRUNCATE / DROP against ``devorg`` (or a server DB) raises, never wipes."""
    for action in ("TRUNCATE", "DROP TABLE", "DROP DATABASE"):
        with pytest.raises(RuntimeError, match=r"refusing to (?:TRUNCATE|DROP)"):
            _pg.refuse_operational(_pg.OPERATIONAL_DBNAME, action=action)
    # The same guard covers the server's own system databases.
    for system in ("postgres", "template0", "template1"):
        with pytest.raises(RuntimeError, match="is protected"):
            _pg.refuse_operational(system, action="TRUNCATE")
    # A disposable database name is not protected: the guard lets it through.
    _pg.refuse_operational("devorg_test_123456", action="TRUNCATE")


def test_disposable_database_is_never_the_operational_one(pg_test_dsn: str | None) -> None:
    """The run's disposable database name is fresh, never ``devorg``."""
    if pg_test_dsn is None:
        pytest.skip("PostgreSQL is not reachable; skipping the disposable-database check")
    name = _pg.dbname_of(pg_test_dsn)
    assert name.startswith("devorg_test_")
    assert name not in _pg.PROTECTED_DBNAMES
    assert name != _pg.OPERATIONAL_DBNAME


def _database_names(dsn: str) -> set[str]:
    """Every database on the server ``dsn`` points at."""
    with psycopg.connect(dsn) as conn:
        return {row[0] for row in conn.execute("SELECT datname FROM pg_database")}


def test_the_end_of_run_cleanup_drops_a_database_with_an_open_connection(
    pg_test_dsn: str | None,
) -> None:
    """A connection a test forgot to close does not leave the database behind."""
    if pg_test_dsn is None:
        pytest.skip(_pg.SKIP_REASON)
    dsn = _pg.create_disposable_dsn()
    assert dsn is not None
    forgotten = psycopg.connect(dsn)
    try:
        _pg.drop_disposable_dsn(dsn)
        assert _pg.dbname_of(dsn) not in _database_names(pg_test_dsn)
    finally:
        forgotten.close()


def _dead_pid() -> int:
    """The id of a process that has just ended."""
    process = subprocess.Popen([sys.executable, "-c", ""])
    process.wait()
    return process.pid


def test_a_new_run_drops_a_dead_runs_database_and_keeps_a_live_ones(
    pg_test_dsn: str | None,
) -> None:
    """Making a database removes a dead run's leftover, and nothing else."""
    if pg_test_dsn is None:
        pytest.skip(_pg.SKIP_REASON)
    dead = f"devorg_test_{_dead_pid()}_abcdef"
    live = f"devorg_test_{os.getppid()}_abcdef"
    unrelated = f"devorg_kept_{os.getpid()}"
    with psycopg.connect(pg_test_dsn, autocommit=True) as conn:
        for name in (dead, live, unrelated):
            conn.execute(f'CREATE DATABASE "{name}"')
        new = None
        try:
            new = _pg.create_disposable_dsn()
            names = _database_names(pg_test_dsn)
            assert dead not in names
            assert {live, unrelated, _pg.dbname_of(pg_test_dsn)} <= names
        finally:
            if new is not None:
                _pg.drop_disposable_dsn(new)
            for name in (dead, live, unrelated):
                conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def test_only_a_dead_runs_database_counts_as_a_leftover(monkeypatch) -> None:
    """With every process gone, the operational and server databases still stay."""
    monkeypatch.setattr(_pg, "pid_alive", lambda _pid: False)
    assert _pg.is_leftover("devorg_test_123_abcdef")
    for name in (*_pg.PROTECTED_DBNAMES, "devorg_test_notes", "my_devorg_test_123_abcdef"):
        assert not _pg.is_leftover(name)


def test_nothing_is_dropped_on_another_machines_server() -> None:
    """A process id says nothing about a run on another machine, so all is kept."""
    # A fake without ``execute``: any query at all would fail the test.
    remote = SimpleNamespace(info=SimpleNamespace(host="db.example.org"))
    _pg.drop_leftovers(remote)


def test_no_pg_module_defaults_to_the_operational_database() -> None:
    """None of the five PostgreSQL test modules falls back to ``dbname=devorg``.

    Each now gets its DSN from the ``pg_test_dsn`` fixture (provisioned by
    ``conftest``), so a destructive setup cannot target the operational
    database even by accident. This scan runs without a database, so CI always
    checks it.
    """
    needle = "dbname=devorg"
    offenders = []
    for module in PG_MODULES:
        text = (ROOT / module).read_text()
        if needle in text:
            offenders.append(module)
    assert not offenders, (
        "a PostgreSQL test module still hard-codes the operational database in "
        "a connection string: " + ", ".join(offenders)
    )


def test_a_destructive_helper_refuses_a_database_it_was_not_given() -> None:
    """The wipe/drop guards accept only the database provisioned for the run.

    The follow-up review noted the guard accepts arbitrary other names rather
    than requiring the database provisioned for this run. A destructive helper
    with an explicit ``expected`` (the provisioned database) must refuse any
    other database, protected or not.
    """
    with pytest.raises(RuntimeError, match="not the disposable database"):
        _pg.refuse_operational("some_other_db", action="TRUNCATE", expected="devorg_test_abc")
    # The provisioned database itself is accepted.
    _pg.refuse_operational("devorg_test_abc", action="TRUNCATE", expected="devorg_test_abc")


def test_provisioning_failure_raises_when_a_base_dsn_is_configured(monkeypatch) -> None:
    """A misconfigured integration lane fails visibly, not by silent skip.

    A provisioning failure raises ProvisioningError instead of returning None
    in any lane where the database is required: DEVORG_PG_DSN set explicitly,
    or CI set (GitHub always sets CI). That way a required database
    integration job cannot silently drop its evidence. Only a purely ad-hoc
    local run with neither variable (the pre-existing skip path) returns None.
    Each lane is forced deterministically so CI never changes the outcome.
    """
    bad = _UNREACHABLE

    # The explicit-DSN lane fails visibly.
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setenv("DEVORG_PG_DSN", bad)
    monkeypatch.setattr(_pg, "base_dsn", lambda: bad)
    with pytest.raises(_pg.ProvisioningError, match="could not be provisioned"):
        _pg.create_disposable_dsn()

    # The CI lane (no explicit DSN) fails visibly too.
    monkeypatch.setenv("CI", "true")
    monkeypatch.delenv("DEVORG_PG_DSN", raising=False)
    with pytest.raises(_pg.ProvisioningError, match="could not be provisioned"):
        _pg.create_disposable_dsn()

    # Only a run with no connection string at all skips (issue #270).
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("DEVORG_PG_DSN", raising=False)
    monkeypatch.setattr(_pg, "base_dsn", lambda: None)
    assert _pg.create_disposable_dsn() is None


def test_provisioning_failure_raises_when_ci_is_set(monkeypatch) -> None:
    """The durable-store evidence must not be dropped by a silent skip in CI.

    GitHub Actions sets ``CI`` for every run, so CI must not be treated like
    an ad-hoc local run without a database. The same guard that refuses to
    skip with an explicit ``DEVORG_PG_DSN`` also refuses to skip in CI: if the
    postgres service in ``checks.yml`` is unreachable or misconfigured, the
    database tests fail loudly instead of passing by skipping themselves.
    """
    monkeypatch.delenv("DEVORG_PG_DSN", raising=False)
    monkeypatch.setenv("CI", "true")
    monkeypatch.setattr(_pg, "base_dsn", lambda: _UNREACHABLE)
    with pytest.raises(_pg.ProvisioningError, match="could not be provisioned"):
        _pg.create_disposable_dsn()
