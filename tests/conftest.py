"""Test-wide fixtures for the PostgreSQL-backed suite (t-GH-166).

The five PostgreSQL test modules connect through a disposable database
provisioned once per worker process and dropped when the run ends. The
``pg_test_dsn`` session fixture is the single place that owns that lifecycle:
it provisions the database (via ``_pg``), hands its DSN to any fixture that
needs it, and drops the database on teardown. ``dev-org check`` and CI run the
same pytest configuration, so they share this isolation.

The suite also runs on the machine the operator works on, next to live
sessions. ``the_machine_is_left_alone`` is the guard for that: no test may stop
a process, remove a working copy or delete a branch for real.
"""

from __future__ import annotations

import _pg
import pytest

from dev_org import service

#: The helpers that change the machine for real. The loop's start-up clean-up
#: is their only caller, and a test reaches them by running the ``work``
#: command without replacing that step.
DESTRUCTIVE_HELPERS = ("_kill_process", "_remove_worktree", "_discard_branch")


@pytest.fixture(autouse=True)
def the_machine_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Fail a test that reaches a helper which changes the machine, instead of letting it.

    Every test gets the three helpers replaced. A test that reaches one fails
    on the spot, and once more when it ends in case something swallowed the
    first failure. The value is the list of helpers reached, so the test that
    proves this guard can read it and clear it.
    """
    reached: list[str] = []

    def refuse(name: str) -> object:
        def refused(*_args: object, **_kwargs: object) -> None:
            reached.append(name)
            pytest.fail(
                f"this test reached service.{name}, which changes the machine for real; "
                "replace the loop's clean-up step in the test instead"
            )

        return refused

    for name in DESTRUCTIVE_HELPERS:
        monkeypatch.setattr(service, name, refuse(name))
    yield reached
    if reached:
        pytest.fail(f"this test reached {', '.join(reached)}, which change the machine for real")


@pytest.fixture(scope="session")
def pg_test_dsn() -> str | None:
    """The DSN of this run's disposable database, provisioned and then dropped.

    One disposable database per worker process, created from the server in the
    base DSN and never the operational ``devorg``. ``None`` when the server is
    unreachable in an optional local lane, so the durable-store tests skip as
    they always have; an explicit DSN or CI makes provisioning fail instead.
    The database is created on first use and dropped when the session ends.
    """
    dsn = _pg.create_disposable_dsn()
    yield dsn
    if dsn is not None:
        _pg.drop_disposable_dsn(dsn)
