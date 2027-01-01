"""dev-org follow shows the durable event stream, timestamped (issue #149).

follow was a work-view summary that hid the trace; the name promised the
event stream. It now reads the durable log (PostgreSQL) and prints each
event with its timestamp; when the durable log is unreachable it falls back
to the temporary trace and says so, never pretending to a full history.
"""

from __future__ import annotations

import importlib
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import psycopg
import pytest

from dev_org.foundation.state import PostgresStore
from dev_org.foundation.state.models import Event
from dev_org.service.journal.follow.watch import durable_events

if TYPE_CHECKING:
    from collections.abc import Iterator

# The shared tests folder's database helper; this folder's conftest puts it on the path.
_pg = importlib.import_module("_pg")


@pytest.fixture
def durable(pg_test_dsn: str | None) -> Iterator[PostgresStore]:
    """A durable store on the disposable database; skipped when unreachable.

    Never the operational ``devorg`` (t-GH-166): the fixture connects to the
    run's disposable database, so ``TRUNCATE`` and the events it reads cannot
    reach pilot history.
    """
    if pg_test_dsn is None:
        pytest.skip(_pg.SKIP_REASON)
    try:
        conn = psycopg.connect(pg_test_dsn)
    except Exception:  # noqa: BLE001 - no database reachable
        pytest.skip("PostgreSQL is not reachable")
    store = PostgresStore(conn)
    _pg.wipe(pg_test_dsn)
    yield store
    conn.close()
    _pg.wipe(pg_test_dsn)


def test_durable_events_returns_the_log_in_order(
    durable: PostgresStore, monkeypatch: pytest.MonkeyPatch, pg_test_dsn: str | None
) -> None:
    """durable_events reads the durable log, in insertion order."""
    assert pg_test_dsn is not None  # the fixture already skipped if None
    # Point the CLI's own DSN at the disposable database so the helper reads
    # the same isolated log the fixture wrote — not the operational one.
    monkeypatch.setenv("DEVORG_PG_DSN", pg_test_dsn)
    at = datetime.now(UTC)
    durable.append_event(
        Event(
            id="ev-1",
            event_type="session.started",
            organization_id="o-1",
            project_id="p-1",
            task_id="t-1",
            source="opencode",
            occurred_at=at,
        )
    )
    durable.append_event(
        Event(
            id="ev-2",
            event_type="task.progress",
            organization_id="o-1",
            project_id="p-1",
            task_id="t-1",
            source="opencode",
            occurred_at=at,
        )
    )

    events = durable_events()
    assert events is not None
    assert [e.id for e in events] == ["ev-1", "ev-2"]  # in order, no task needed


def test_durable_events_returns_none_when_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    """No durable log: the helper returns None so follow falls back honestly."""
    monkeypatch.setenv("DEVORG_PG_DSN", "host=localhost port=1 dbname=x user=x")
    assert durable_events() is None
