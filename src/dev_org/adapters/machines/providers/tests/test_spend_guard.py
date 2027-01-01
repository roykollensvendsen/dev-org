"""A rented machine is not started without a spending cap two processes share.

Issue #345 (epic #198). A paid run is off by default (specification 7.2):
it needs an explicit go, a daily cap in dollars, and the durable operations
journal. ``SpendGuard`` reserves the most a machine can cost (its rate times
its lifetime) as a row in that journal before the machine is made, and
settles the row once the machine has ended. The day's total is the sum of
the day's rows, so every process that shares the journal shares the cap.

The criteria, and where each is shown:

1. A create that would pass the cap is refused, also when two processes
   reserve at once. The cap is shown on one guard, and the concurrent case
   with two operating-system processes against a real PostgreSQL, the
   second reserving while the first holds its row uncommitted.
2. A paid backend is refused when the journal is the in-memory one, which
   is what the delivery entry silently falls back to today.
3. An unknown cost is recorded as unknown, never as zero (acceptance case
   A66: the budget frame holds).

The refusals that need no database run everywhere. Everything that needs
the journal runs against the run's disposable PostgreSQL database and skips
where none is reachable, exactly like ``test_pg_store.py``.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import time
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

import _pg
import psycopg
import pytest

from dev_org.adapters.gateway.service import OperationJournal
from dev_org.adapters.machines.providers.spend import (
    CAP_SETTING,
    GO_SWITCH,
    Reservation,
    SpendGuard,
    SpendRefused,
)
from dev_org.foundation.state import PostgresOperationJournal, PostgresStore

if TYPE_CHECKING:
    from collections.abc import Iterator

#: A paid run that has been switched on, with Roy's own cap of 1 USD a day.
GO = {GO_SWITCH: "on", CAP_SETTING: "1"}
NOON = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


def _guard(journal: object, environ: dict[str, str] | None = None) -> SpendGuard:
    """A guard reading the given settings, on a fixed day."""
    return SpendGuard(journal, environ=GO if environ is None else environ, now=lambda: NOON)


def _reserve(guard: SpendGuard, key: str, usd_per_hour: str, lifetime_s: int = 3600) -> Reservation:
    return guard.reserve(
        backend="cathedral",
        key=key,
        rate_usd_per_hour=Decimal(usd_per_hour),
        lifetime_s=lifetime_s,
    )


# -- refusals that need no database -----------------------------------------


@pytest.mark.parametrize("value", ["", "off", "yes", "ON", "1"])
def test_a_paid_run_is_refused_unless_the_switch_is_exactly_on(value: str) -> None:
    """Off by default: anything but ``on`` is off, as with remote dispatch."""
    environ = {CAP_SETTING: "1"} if value == "" else {GO_SWITCH: value, CAP_SETTING: "1"}
    journal = OperationJournal()
    with pytest.raises(SpendRefused, match=GO_SWITCH):
        _reserve(_guard(journal, environ), "k1", "0.01")
    assert journal.recorded("spend") == []


@pytest.mark.parametrize("cap", [None, "", "0", "-1", "abc", "NaN", "inf"])
def test_a_paid_run_without_a_usable_cap_is_refused(cap: str | None) -> None:
    """No cap means refuse; there is no built-in default amount."""
    environ = {GO_SWITCH: "on"} if cap is None else {GO_SWITCH: "on", CAP_SETTING: cap}
    with pytest.raises(SpendRefused, match=CAP_SETTING):
        _reserve(_guard(OperationJournal(), environ), "k1", "0.01")


def test_a_paid_run_is_refused_on_the_in_memory_journal() -> None:
    """The in-memory journal dies with its process, so it cannot hold a shared cap."""
    journal = OperationJournal()
    with pytest.raises(SpendRefused, match="PostgreSQL") as refused:
        _reserve(_guard(journal), "k1", "0.01")
    assert "cathedral" in str(refused.value)
    assert journal.recorded("spend") == []


@pytest.mark.parametrize(("rate", "lifetime_s"), [(None, 60), ("0.01", None)])
def test_an_unknown_rate_or_lifetime_is_refused(rate: str | None, lifetime_s: int | None) -> None:
    """Without a rate or a lifetime there is no worst case to hold against the cap."""
    with pytest.raises(SpendRefused, match="unknown"):
        _guard(OperationJournal()).reserve(
            backend="cathedral",
            key="k1",
            rate_usd_per_hour=None if rate is None else Decimal(rate),
            lifetime_s=lifetime_s,
        )


@pytest.mark.parametrize(("rate", "lifetime_s"), [("0", 60), ("-1", 60), ("0.01", 0), ("0.01", -5)])
def test_a_reservation_needs_a_positive_rate_and_lifetime(rate: str, lifetime_s: int) -> None:
    """A rate or lifetime of nothing would reserve nothing and let any create through."""
    with pytest.raises(ValueError, match="positive"):
        _reserve(_guard(OperationJournal()), "k1", rate, lifetime_s)


# -- the cap, against the durable journal ------------------------------------


@pytest.fixture
def pg_dsn(pg_test_dsn: str | None) -> str:
    """The run's disposable database, emptied; skipped where none is reachable."""
    if pg_test_dsn is None:
        pytest.skip("PostgreSQL is not reachable; skipping the shared-cap evidence")
    try:
        conn = psycopg.connect(pg_test_dsn)
    except Exception:  # noqa: BLE001 - any failure to reach PostgreSQL skips
        pytest.skip("PostgreSQL is not reachable; skipping the shared-cap evidence")
    try:
        PostgresStore(conn)
        _pg.wipe_connection(conn, expected=_pg.dbname_of(pg_test_dsn))
    finally:
        conn.close()
    return pg_test_dsn


@pytest.fixture
def journal(pg_dsn: str) -> Iterator[PostgresOperationJournal]:
    """The durable operations journal on its own connection."""
    conn = psycopg.connect(pg_dsn)
    try:
        yield PostgresOperationJournal(store=PostgresStore(conn))
    finally:
        conn.close()


def _day_total(journal: PostgresOperationJournal) -> Decimal:
    return sum((Decimal(str(row["charge_usd"])) for row in journal.recorded("spend")), Decimal(0))


def test_a_reservation_is_rate_times_lifetime_and_is_journaled(journal: PostgresOperationJournal) -> None:
    """The journal row is written before the create and names what it reserved."""
    reservation = _reserve(_guard(journal), "room-1", "0.36", lifetime_s=600)
    assert reservation.reserved_usd == Decimal("0.06")
    assert reservation.day == "2026-12-04"
    row = journal.get(reservation.operation_key)
    assert row is not None
    assert row["operation"] == "spend"
    assert row["status"] == "reserved"
    assert row["backend"] == "cathedral"
    assert Decimal(str(row["charge_usd"])) == Decimal("0.06")


def test_a_create_that_would_pass_the_cap_is_refused(journal: PostgresOperationJournal) -> None:
    """0.6 and 0.4 fit in 1 USD; one cent more does not."""
    guard = _guard(journal)
    _reserve(guard, "room-1", "0.6")
    _reserve(guard, "room-2", "0.4")
    with pytest.raises(SpendRefused, match=CAP_SETTING):
        _reserve(guard, "room-3", "0.01")
    assert journal.get("spend-room-3") is None
    assert _day_total(journal) == Decimal("1.0")


def test_asking_for_room_under_the_cap_reads_and_never_holds(journal: PostgresOperationJournal) -> None:
    """A dry run gets the answer a reservation would, and leaves no row behind."""
    guard = _guard(journal)
    _reserve(guard, "room-1", "0.6")
    left = guard.room_left(backend="cathedral", rate_usd_per_hour=Decimal("0.4"), lifetime_s=3600)
    assert left == Decimal("0.4")
    with pytest.raises(SpendRefused, match=r"already reserved 0\.6 USD"):
        guard.room_left(backend="cathedral", rate_usd_per_hour=Decimal("0.41"), lifetime_s=3600)
    assert _day_total(journal) == Decimal("0.6")


def test_the_same_key_twice_reserves_once(journal: PostgresOperationJournal) -> None:
    """A retried create resends its idempotency key; the reservation is not doubled."""
    guard = _guard(journal)
    first = _reserve(guard, "room-1", "0.7")
    again = _reserve(guard, "room-1", "0.7")
    assert again == first
    assert _day_total(journal) == Decimal("0.7")


def test_a_known_cost_replaces_the_reservation(journal: PostgresOperationJournal) -> None:
    """Once the machine has ended, what it cost counts against the day, not the worst case."""
    guard = _guard(journal)
    reservation = _reserve(guard, "room-1", "0.9")
    guard.settle(reservation, Decimal("0.0021"))
    row = journal.get(reservation.operation_key)
    assert row is not None
    assert row["status"] == "settled"
    assert Decimal(str(row["cost_usd"])) == Decimal("0.0021")
    _reserve(guard, "room-2", "0.9")  # fits now that room-1 cost almost nothing


def test_an_unknown_cost_is_recorded_as_unknown_never_as_zero(journal: PostgresOperationJournal) -> None:
    """A66: the budget frame holds when the provider cannot say what a machine cost.

    The row keeps ``None`` for the cost, and the day still counts the whole
    reservation, so a machine whose cost nobody knows cannot free room under
    the cap.
    """
    guard = _guard(journal)
    reservation = _reserve(guard, "room-1", "0.9")
    guard.settle(reservation, None)
    row = journal.get(reservation.operation_key)
    assert row is not None
    assert row["status"] == "unknown"
    assert row["cost_usd"] is None
    assert Decimal(str(row["charge_usd"])) == Decimal("0.9")
    with pytest.raises(SpendRefused):
        _reserve(guard, "room-2", "0.2")


def test_rows_of_another_day_do_not_count(journal: PostgresOperationJournal) -> None:
    """The cap is per day: yesterday's spending does not block today."""
    yesterday = SpendGuard(journal, environ=GO, now=lambda: datetime(2026, 12, 3, 23, 0, tzinfo=UTC))
    _reserve(yesterday, "room-1", "0.9")
    _reserve(_guard(journal), "room-2", "0.9")


def test_a_reused_key_with_a_bigger_reservation_is_refused(journal: PostgresOperationJournal) -> None:
    """A key covers one reservation; reusing it for more cannot skip the cap check."""
    guard = _guard(journal)
    _reserve(guard, "room-1", "0.1")
    with pytest.raises(SpendRefused, match="room-1"):
        _reserve(guard, "room-1", "5")
    assert _day_total(journal) == Decimal("0.1")


def test_a_key_from_another_day_is_refused_today(journal: PostgresOperationJournal) -> None:
    """Yesterday's key brings back nothing today: a new day needs a new reservation."""
    yesterday = SpendGuard(journal, environ=GO, now=lambda: datetime(2026, 12, 3, 23, 0, tzinfo=UTC))
    _reserve(yesterday, "room-1", "0.9")
    with pytest.raises(SpendRefused, match="room-1"):
        _reserve(_guard(journal), "room-1", "0.9")


def test_a_failed_reservation_does_not_keep_the_day_locked(pg_dsn: str) -> None:
    """A reservation that fails after taking the day's lock gives the lock back.

    The database refuses a NUL character inside a JSON value, so this insert
    fails after the lock is taken. Without a rollback the connection would sit
    in a failed transaction that still holds the lock, and every other
    process reserving for that day would wait on it for ever.
    """
    failing = psycopg.connect(pg_dsn)
    other = psycopg.connect(pg_dsn)
    try:
        store = PostgresStore(failing)
        row: dict[str, object] = {
            "operation_key": "spend-broken",
            "operation": "spend",
            "day": "2026-12-04",
            "backend": "cathe\x00dral",
            "charge_usd": "0.1",
        }
        with pytest.raises(psycopg.Error):
            store.reserve_within_cap(row, cap=Decimal(1))
        assert failing.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
        other.execute("SET lock_timeout = '2s'")
        other.commit()
        journal = PostgresOperationJournal(store=PostgresStore(other))
        _reserve(_guard(journal), "room-1", "0.1")
    finally:
        failing.close()
        other.close()


#: One competitor, a separate operating-system process with its own
#: connection. ``hold`` reserves 0.6 of the 1 USD cap inside a transaction and
#: keeps it open until a line arrives on its input, so its row is written but
#: not yet visible to anyone else. ``reserve`` says it is ready and then
#: reserves 0.6 at once. Each prints what happened.
_COMPETITOR = textwrap.dedent(
    """
    import json, sys
    from datetime import UTC, datetime
    from decimal import Decimal

    import psycopg

    from dev_org.adapters.machines.providers.spend import SpendGuard, SpendRefused
    from dev_org.foundation.state import PostgresOperationJournal, PostgresStore

    dsn, key, mode, environ = sys.argv[1], sys.argv[2], sys.argv[3], json.loads(sys.argv[4])
    store = PostgresStore(psycopg.connect(dsn))
    guard = SpendGuard(
        PostgresOperationJournal(store=store),
        environ=environ,
        now=lambda: datetime(2026, 12, 4, 12, 0, tzinfo=UTC),
    )

    def reserve():
        guard.reserve(backend="cathedral", key=key, rate_usd_per_hour=Decimal("0.6"), lifetime_s=3600)

    try:
        if mode == "hold":
            with store.atomic():
                reserve()
                print("held", flush=True)
                sys.stdin.readline()
        else:
            print("ready", flush=True)
            reserve()
    except SpendRefused:
        print("refused", flush=True)
    else:
        print("reserved", flush=True)
    """
)


def _competitor(pg_dsn: str, key: str, mode: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-c", _COMPETITOR, pg_dsn, key, mode, json.dumps(GO)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )


def _wait_until_blocked_or_done(pg_dsn: str, proc: subprocess.Popen[str]) -> None:
    """Return once ``proc`` has finished or some session waits on a lock."""
    conn = psycopg.connect(pg_dsn, autocommit=True)
    try:
        deadline = time.monotonic() + 30
        while proc.poll() is None:
            waiting = conn.execute("SELECT count(*) FROM pg_locks WHERE NOT granted").fetchone()
            if waiting is not None and waiting[0] > 0:
                return
            assert time.monotonic() < deadline, "the second process neither finished nor waited"
            time.sleep(0.01)
    finally:
        conn.close()


def test_two_processes_reserving_at_once_share_one_cap(pg_dsn: str) -> None:
    """Two processes reserve 0.6 of a 1 USD cap at the same moment; one is refused.

    The first process has reserved and not yet committed when the second
    reserves, which is the moment a check followed by a separate insert gets
    wrong: the second would see a day with nothing spent and get through as
    well. With the day's lock the second waits until the first commits, then
    sees its row and is refused. The test lets the first commit only once the
    second is either waiting on a lock or finished, so the overlap is forced
    rather than left to timing.
    """
    holder = _competitor(pg_dsn, "race-a", "hold")
    second: subprocess.Popen[str] | None = None
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "held"
        second = _competitor(pg_dsn, "race-b", "reserve")
        assert second.stdout is not None
        assert second.stdout.readline().strip() == "ready"
        _wait_until_blocked_or_done(pg_dsn, second)
        first_outcome = holder.communicate(input="\n", timeout=60)[0].strip()
        second_outcome = second.communicate(timeout=60)[0].strip()
    finally:
        holder.kill()
        if second is not None:
            second.kill()
    assert (first_outcome, second_outcome) == ("reserved", "refused")
    conn = psycopg.connect(pg_dsn)
    try:
        total = _day_total(PostgresOperationJournal(store=PostgresStore(conn)))
    finally:
        conn.close()
    assert total == Decimal("0.6")
