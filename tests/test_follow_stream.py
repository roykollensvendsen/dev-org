"""dev-org follow shows the durable event stream, timestamped (issue #149).

follow was a work-view summary that hid the trace; the name promised the
event stream. It now reads the durable log (PostgreSQL) and prints each
event with its timestamp; when the durable log is unreachable it falls back
to the temporary trace and says so, never pretending to a full history.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime

import psycopg
import pytest

from dev_org import cli
from dev_org.state import PostgresStore
from dev_org.state.models import Event

DSN = os.environ.get("DEVORG_PG_DSN", "host=localhost port=5432 dbname=devorg user=postgres password=devorg")


def _wipe() -> None:
    """Empty the events and tasks tables so a test starts clean.

    Uses ``TRUNCATE``, not ``DELETE``: the event table is append-only at the
    storage layer (a DELETE trigger refuses any delete, issue #154).
    """
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        cur.execute("TRUNCATE devorg_events, devorg_tasks RESTART IDENTITY")


@pytest.fixture
def durable() -> PostgresStore | None:
    """A durable store on the real database; skipped when unreachable."""
    try:
        conn = psycopg.connect(DSN)
    except Exception:  # noqa: BLE001 - no database reachable
        pytest.skip("PostgreSQL is not reachable")
    store = PostgresStore(conn)
    _wipe()
    yield store
    conn.close()
    _wipe()


def test_durable_events_returns_the_log_in_order(durable) -> None:
    """_durable_events reads the durable log, in insertion order."""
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

    events = cli._durable_events()  # noqa: SLF001 - direct helper test
    assert events is not None
    assert [e.id for e in events] == ["ev-1", "ev-2"]  # in order, no task needed


def test_durable_events_returns_none_when_unreachable(monkeypatch) -> None:
    """No durable log: the helper returns None so follow falls back honestly."""
    monkeypatch.setenv("DEVORG_PG_DSN", "host=localhost port=1 dbname=x user=x password=x")
    assert cli._durable_events() is None  # noqa: SLF001 - direct helper test
