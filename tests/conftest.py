"""Test-wide fixtures for the PostgreSQL-backed suite (t-GH-166).

The five PostgreSQL test modules connect through a disposable database
provisioned once per worker process and dropped when the run ends. The
``pg_test_dsn`` session fixture is the single place that owns that lifecycle:
it provisions the database (via ``_pg``), hands its DSN to any fixture that
needs it, and drops the database on teardown. ``dev-org check`` and CI run the
same pytest configuration, so they share this isolation.

The suite also runs on the machine the operator works on, next to live
sessions. ``the_machine_is_left_alone`` is the guard for that: no test may stop
a process, remove a working copy or delete a branch for real. The operator's
log is guarded the same way: ``the_operators_log_is_left_alone`` compares its
store and kept-events file byte for byte before and after the suite (DEL-R38,
LOG-R9).

A test that starts a real engine is opt-in: it carries the ``real_engine``
marker, and the marker is skipped unless the operator passes ``--real-engines``
or sets ``DEVORG_REAL_ENGINES=1``. The default suite therefore starts no
engine and makes no provider call (t-GH-384).
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import _pg
import pytest

from dev_org import service
from dev_org.core.log import KEPT_FILENAME, LOG_DIR_ENV, STORE_FILENAME, operator_place

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

#: The helpers that change the machine for real. The loop's start-up clean-up
#: is their only caller, and a test reaches them by running the ``work``
#: command without replacing that step.
DESTRUCTIVE_HELPERS = ("_kill_process", "_remove_worktree", "_discard_branch")

#: The explicit go for a test that starts a real engine.
REAL_ENGINES_ENV = "DEVORG_REAL_ENGINES"

#: The marker such a test carries.
REAL_ENGINE_MARKER = "real_engine"

#: How the operator opts in, named in the marker and in every skip reason.
REAL_ENGINES_OPT_IN = f"--real-engines or {REAL_ENGINES_ENV}=1"


def pytest_addoption(parser: pytest.Parser) -> None:
    """Add the opt-in flag for real-engine tests."""
    parser.addoption(
        "--real-engines",
        action="store_true",
        default=False,
        help=f"run tests marked {REAL_ENGINE_MARKER} (also {REAL_ENGINES_ENV}=1)",
    )


def pytest_configure(config: pytest.Config) -> None:
    """Register the real-engine marker, so no test needs a warning filter."""
    config.addinivalue_line(
        "markers",
        f"{REAL_ENGINE_MARKER}: starts a real engine process; opt in with {REAL_ENGINES_OPT_IN}",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip every real-engine test unless the operator opted in."""
    if config.getoption("real_engines") or os.environ.get(REAL_ENGINES_ENV) == "1":
        return
    skip = pytest.mark.skip(reason=f"needs a real engine: opt in with {REAL_ENGINES_OPT_IN}")
    for item in items:
        if REAL_ENGINE_MARKER in item.keywords:
            item.add_marker(skip)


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


def _operator_log_bytes(place: Path, name: str) -> bytes | None:
    """One operator log file's bytes, or None when it does not exist."""
    try:
        return (place / name).read_bytes()
    except FileNotFoundError:
        return None


@pytest.fixture(scope="session", autouse=True)
def the_operators_log_is_left_alone(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[None]:
    """Fail the suite if a test changed the operator's log store or kept file.

    DEL-R38 and LOG-R9 fix that tests never touch the operator's live log.
    The suite points the one log setting at a temporary place of its own, so a
    test that writes through the store lands there and never in the operator's
    place; a writer under a test still refuses the operator's place when a test
    names it explicitly. The guard then compares the operator's store and kept
    file byte for byte before and after, and catches anything that gets around
    both (a subprocess without the test marker, a script writing the file
    directly). The comparison is over the exact bytes, so a rewritten or
    truncated file fails as well as an appended entry.
    """
    place = operator_place()
    names = (STORE_FILENAME, KEPT_FILENAME)
    before = {name: _operator_log_bytes(place, name) for name in names}
    own_place = pytest.MonkeyPatch()
    own_place.setenv(LOG_DIR_ENV, str(tmp_path_factory.mktemp("log")))
    yield
    own_place.undo()
    after = {name: _operator_log_bytes(place, name) for name in names}
    changed = [name for name in names if before[name] != after[name]]
    if changed:
        pytest.fail(
            "the operator's log changed during the suite ("
            + ", ".join(changed)
            + "); a test must write to a store and state folder of its own (LOG-R9). "
            "A delivery running on this machine at the same time also changes the log, "
            "so run the suite while no delivery is in flight."
        )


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
