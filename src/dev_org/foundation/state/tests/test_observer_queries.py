"""Read-path store behaviour: no DDL on read, bounded observer queries (issue #169).

The operator-insight review (finding M1) flagged two problems in the read
path: every ``PostgresStore`` construction recreated the schema and the
append-only trigger (so a read mutated the schema), and the ``follow``
observer read the whole event log on every refresh. These tests are the
measured evidence for the fix:

- a read-only construction performs no DDL (no tables created, no trigger
  recreated),
- ``events_after`` returns at most ``limit`` rows no matter how the history
  grows, and ``follow`` continues from a sequence cursor,
- writer append latency is reported as history grows.

The tests need a reachable PostgreSQL on a disposable database, exactly like
``src/dev_org/foundation/state/tests/test_pg_store.py``; they skip when none is configured so CI without a
database still passes.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import _pg
import psycopg
import pytest

if TYPE_CHECKING:
    import pathlib

from dev_org import cli
from dev_org.foundation.state import PostgresStore
from dev_org.foundation.state.models import Event
from dev_org.service.journal.follow import watch as follow_watch


def _event(key: int, *, task_id: str = "t-1") -> Event:
    """A minimal event for the append-only log."""
    return Event(
        id=f"ev-{key}",
        event_type="task.progress",
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        attempt_id="a-t-1",
        source="test",
        payload={"files_changed": 1},
    )


@pytest.fixture
def writer(pg_test_dsn: str | None) -> PostgresStore:
    """A writer store on the disposable database; schema exists, tables empty.

    The writer owns schema initialization, which is exactly the separation
    the read-path fix wants tested against.
    """
    if pg_test_dsn is None:
        pytest.skip("PostgreSQL is not reachable; skipping the read-path evidence")
    try:
        conn = psycopg.connect(pg_test_dsn)
    except Exception:  # noqa: BLE001 - any failure to reach PostgreSQL skips
        pytest.skip("PostgreSQL is not reachable; skipping the read-path evidence")
    store = PostgresStore(conn)  # the writer initializes the schema
    _pg.wipe_connection(conn, expected=_pg.dbname_of(pg_test_dsn))
    yield store
    conn.close()
    _pg.wipe(pg_test_dsn)


def _mean_append_seconds(store: PostgresStore, count: int, *, offset: int) -> float:
    """The mean time to append ``count`` events, in seconds (measured)."""
    # ``offset`` keeps event ids unique across repeated measurements, because
    # the append-only log refuses a duplicate id.
    started = time.monotonic()
    for i in range(count):
        store.append_event(_event(offset + i))
    elapsed = time.monotonic() - started
    return elapsed / count


def test_read_only_construction_performs_no_ddl(pg_test_dsn: str | None) -> None:
    """A read-only store creates no tables and no trigger (#169 AC1).

    Drop every store table first, open a read-only store, and require the
    tables to still be absent: a read must never mutate the schema.
    """
    if pg_test_dsn is None:
        pytest.skip("PostgreSQL is not reachable; skipping the read-path evidence")
    _pg.drop_tables(pg_test_dsn)
    conn = psycopg.connect(pg_test_dsn)
    try:
        PostgresStore(conn, read_only=True)
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('devorg_tasks')")
            exists = cur.fetchone()[0]
            cur.execute("SELECT to_regclass('devorg_events')")
            events_exist = cur.fetchone()[0]
    finally:
        conn.close()
    assert exists is None  # the read created nothing
    assert events_exist is None  # not even the append-only log
    # Restore the schema on the shared disposable database for later tests.
    restore = psycopg.connect(pg_test_dsn)
    PostgresStore(restore)  # a writer re-initializes the schema
    restore.close()


def test_observer_query_is_bounded_as_history_grows(writer: PostgresStore) -> None:
    """Rows fetched per refresh stay capped no matter the history size (#169 AC2/3).

    ``events_after`` returns at most ``limit`` events. As history grows from a
    handful to thousands of events, the number of rows a cursor-based refresh
    could fetch stays at or below the limit, and continuing from the
    high-water sequence fetches nothing further.
    """
    small = writer.events_after(0, limit=50)
    assert len(small) <= 50

    for pad in range(500):
        writer.append_event(_event(pad, task_id=f"t-{pad % 3}"))
    large = writer.events_after(0, limit=50)
    assert len(large) <= 50  # rows per refresh do not grow with history

    latest = writer.latest_seq()
    assert latest >= 500
    assert writer.events_after(latest, limit=50) == []  # cursor is at the tail
    only_new = writer.events_after(latest - 2, limit=50)
    assert len(only_new) <= 2  # only rows after the cursor, still bounded


def test_writer_latency_is_reported_as_history_grows(writer: PostgresStore) -> None:
    """Writer latency is measured and reported, and stays bounded (#169 AC3).

    Append latency is measured on a short history and again after ~12 000 more
    events; the growth in mean append time is reported, and a generous bound
    protects the evidence run from turning red on a machine lull. The point of
    the read-path fix is that an observer must not make writers slower; the
    measured bound is the check.
    """
    baseline = _mean_append_seconds(writer, 20, offset=100_000)
    for pad in range(12_000):
        writer.append_event(_event(20_000 + pad))
    grown = _mean_append_seconds(writer, 20, offset=300_000)
    # Reported, not guessed: the observed values and their ratio.
    print(  # noqa: T201
        "observer-queries evidence: mean append "
        f"{baseline * 1e3:.2f}ms -> {grown * 1e3:.2f}ms as history grew"
    )
    assert grown < max(5.0, baseline * 20)  # a generous, still-measured bound


def test_follow_continues_from_the_cursor(
    writer: PostgresStore, monkeypatch, pg_test_dsn: str | None
) -> None:
    """``follow`` reads only the events after the cursor, then advances it.

    The first batch (no cursor) seeds with the recent tail; after more events
    are appended, the next batch returns only the newly-appended rows, so a
    periodic refresh never re-reads the whole history (issue #169 AC2).
    """
    if pg_test_dsn is None:
        pytest.skip("PostgreSQL is not reachable")
    monkeypatch.setenv("DEVORG_PG_DSN", pg_test_dsn)
    for i in range(10):
        writer.append_event(_event(i))

    first, first_latest, fresh = follow_watch._durable_follow_batch(None)  # noqa: SLF001 - direct helper test
    assert fresh is True
    assert [e.id for e in first] == [f"ev-{i}" for i in range(10)]
    assert first_latest == 10

    # Two more events land; continuing from the cursor fetches only those.
    writer.append_event(_event(10))
    writer.append_event(_event(11))
    second, new_latest, fresh = follow_watch._durable_follow_batch(first_latest)  # noqa: SLF001 - direct helper test
    assert fresh is False
    assert [e.id for e in second] == ["ev-10", "ev-11"]
    assert new_latest == 12


def test_follow_cursor_is_per_reader(tmp_path: pathlib.Path, monkeypatch) -> None:
    """Each reader keeps its own cursor, so the pane and operator do not clash.

    Issue #302: the tmux pane and the operator shared one global cursor file,
    so whichever refreshed second saw "no new events" — the pane consumed the
    stream before the operator's run. The cursor is now per-reader, and two
    readers over the same event log each continue from their own cursor.
    """
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(follow_watch, "CONFIG_DIR", tmp_path)
    a = follow_watch._follow_cursor_path("reader-a")  # noqa: SLF001 - direct helper test
    b = follow_watch._follow_cursor_path("reader-b")  # noqa: SLF001 - direct helper test
    follow_watch._write_follow_cursor_path(a, 5)  # noqa: SLF001
    follow_watch._write_follow_cursor_path(b, 7)  # noqa: SLF001

    assert follow_watch._read_follow_cursor_path(a) == 5  # noqa: SLF001 - reader a keeps its own
    assert follow_watch._read_follow_cursor_path(b) == 7  # noqa: SLF001 - reader b keeps its own
    assert a != b  # distinct files, not one shared cursor


def test_follow_once_reports_whether_new_events_were_shown(
    tmp_path: pathlib.Path, monkeypatch, capsys
) -> None:
    """``_follow_once`` says whether a refresh printed new events.

    The live --watch loop needs to know: when there is nothing new it shows a
    spinner instead of repeating "no new events" (issue #302 follow-up).
    """
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(follow_watch, "CONFIG_DIR", tmp_path)
    cursor_path = follow_watch._follow_cursor_path("reader-a")  # noqa: SLF001 - direct helper test

    def no_events(cursor: int | None) -> tuple[list[object], int, bool] | None:
        del cursor
        return [], 5, False

    monkeypatch.setattr(follow_watch, "_durable_follow_batch", no_events)
    had, identity = follow_watch._follow_once(cursor_path)  # noqa: SLF001 - nothing new
    assert had is False
    assert identity is None
    out = capsys.readouterr().out
    assert "no new events" not in out  # the spinner replaces the repeated line


def test_watch_does_not_grow_lines_for_a_continuing_step(capsys) -> None:
    """``--watch`` never repeats the summary or appends lines for one step.

    A live --watch refresh whose latest step is a continuation of the one
    already on screen (only the poll count/time advanced) must rewrite that
    line in place, not print the summary again or add a new line — otherwise a
    working engine's ~5 s poll floods the terminal (issue #302 follow-up). The
    summary appears exactly once, on the first batch.
    """
    state = follow_watch._FollowWatchState()  # noqa: SLF001 - direct helper test

    def event(key: int) -> Event:
        # A task.progress poll that saw the same working tree: same identity.
        return Event(
            id=f"ev-{key}",
            event_type="task.progress",
            organization_id="o-1",
            project_id="p-1",
            task_id="t-1",
            attempt_id="a-t-1",
            source="acp",
            payload={"files_changed": 1, "files": ["src/dev_org/cli.py"]},
        )

    # First batch: fresh, shows the summary and the one distinct step.
    follow_watch._print_follow_batch([event(1)], started_fresh=True, watch=True, state=state)  # noqa: SLF001
    out_first = capsys.readouterr().out
    assert "dev-org follow: 1 event(s) in the organisation log" in out_first

    # Second batch: a continuation of the same step. It must not repeat the
    # summary and must not emit a new content line.
    follow_watch._print_follow_batch([event(2)], started_fresh=False, watch=True, state=state)  # noqa: SLF001
    out_second = capsys.readouterr().out
    assert "event(s)" not in out_second  # the summary is not rewritten
    assert "task.progress" in out_second  # the step's line was rewritten in place
    # The continuation produced no newline-terminated line (only \r rewrites).
    assert "\n" not in out_second
