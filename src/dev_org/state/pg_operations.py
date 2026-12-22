"""The kept operations' rows in PostgreSQL (issue #3050).

An operation is a kept note that dev-org has started or done something
outside itself, such as opening a pull request, so that a restart does not
do it twice (A39, A01). Each one is a row in ``devorg_operations`` under its
stable operation key. This file saves, claims, reserves and releases those
rows; ``PostgresStore`` creates the table and hands its operation methods on
to here.

Every write takes ``commit``: true when the call is its own transaction,
false inside the store's ``atomic()`` block, which then owns the commit and
the rollback.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from psycopg import Connection

#: How old a pending delivery claim must be before a newer run may take it
#: over. A delivery killed mid-run (a connection drop, a crash) never releases
#: its lease; after this window it is stale and the issue becomes deliverable
#: again (issue #253). Long enough that a genuinely slow-but-alive delivery is
#: never preempted; short enough that a dead one does not block the board
#: overnight. A live delivery renews its claim by completing its work within
#: the window; the delivery budget (engine_budget) is far below this.
_LEASE_TTL_S = 60 * 60  # 1 hour


def save_operation(conn: Connection[Any], operation: dict[str, object], *, commit: bool) -> None:
    """Persist an operation under its key, replacing the row it had before."""
    key = _key_of(operation, "journal")
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO devorg_operations (operation_key, data)
            VALUES (%s, %s)
            ON CONFLICT (operation_key) DO UPDATE SET data = EXCLUDED.data
            """,
            (key, _dump(operation)),
        )
    if commit:
        conn.commit()


def get_operation(conn: Connection[Any], operation_key: str) -> dict[str, object] | None:
    """Return the recorded operation for a key, or None."""
    with conn.cursor() as cur:
        cur.execute("SELECT data FROM devorg_operations WHERE operation_key = %s", (operation_key,))
        row = cur.fetchone()
    return _load(row[0]) if row else None


def try_claim_operation(conn: Connection[Any], operation: dict[str, object], *, commit: bool) -> bool:
    """Conditionally acquire a durable lease on the operation key.

    The insert is conditional (``ON CONFLICT DO NOTHING``): a caller wins
    only when the key was free. A caller retrying a claim it already holds
    (the stored record carries the same ``token``) is a lost-answer retry of
    its own lease, so it counts as winning again; a different ``token`` (a
    restart or another worker) is refused.

    A claim whose ``claimed_at`` is older than ``_LEASE_TTL_S`` is a stale
    lease from a delivery that was killed mid-run and never released it (a
    connection drop, a crash; issue #253). It is taken over: the new caller's
    record replaces the stale one, so a dead delivery can never block its
    issue forever.
    """
    key = _key_of(operation, "claim")
    if _insert_if_free(conn, key, operation, commit=commit):
        return True
    existing = get_operation(conn, key)
    if existing is None:
        return False
    if _token_of(existing) == _token_of(operation):
        return True  # the caller already holds this lease (a lost-answer retry)
    if not _is_stale_lease(existing):
        return False
    # A dead delivery left this claim; a genuinely new run takes it over.
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE devorg_operations SET data = %s WHERE operation_key = %s",
            (_dump(operation), key),
        )
    if commit:
        conn.commit()
    return True


def reserve_within_cap(
    conn: Connection[Any], operation: dict[str, object], *, cap: Decimal, commit: bool
) -> tuple[dict[str, object] | None, Decimal]:
    """Record a charge only while its group's total stays within ``cap``.

    Two processes reserving at once must not both pass a check made before
    either has written, so the check and the insert run under one
    transaction-scoped advisory lock per group: a second reserver waits until
    the first has committed and then sees its row. A key that is already
    recorded is a retry and returns the stored row without charging again.
    Any failure rolls back a standalone call, so the lock is never left with
    a broken transaction.
    """
    key = _key_of(operation, "reserve")
    group = f"{operation.get('operation')}:{operation.get('day')}"
    charge = Decimal(str(operation["charge_usd"]))
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (group,))
            cur.execute("SELECT data FROM devorg_operations WHERE operation_key = %s", (key,))
            existing = cur.fetchone()
            cur.execute(
                "SELECT COALESCE(SUM((data->>'charge_usd')::numeric), 0) FROM devorg_operations "
                "WHERE data->>'operation' = %s AND data->>'day' = %s",
                (operation.get("operation"), operation.get("day")),
            )
            row = cur.fetchone()
            total = Decimal(row[0]) if row else Decimal(0)
            if existing is not None:
                stored: dict[str, object] | None = _load(existing[0])
            elif total + charge > cap:
                stored = None
            else:
                cur.execute(
                    "INSERT INTO devorg_operations (operation_key, data) VALUES (%s, %s)",
                    (key, _dump(operation)),
                )
                stored = operation
    except BaseException:
        # The lock is held until the transaction ends, and other processes
        # wait for it without a timeout, so a failure must end it at once.
        # Inside atomic() the outermost block owns that rollback.
        if commit:
            conn.rollback()
        raise
    if commit:
        conn.commit()  # also releases the advisory lock
    return stored, total


def release_operation(conn: Connection[Any], operation_key: str, *, commit: bool) -> None:
    """Delete the key's row, so a later, genuinely new delivery can claim it."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM devorg_operations WHERE operation_key = %s", (operation_key,))
    if commit:
        conn.commit()


def operations_of(conn: Connection[Any], operation: str) -> list[dict[str, object]]:
    """Return every recorded operation of a kind, ordered by status."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT data FROM devorg_operations WHERE data->>'operation' = %s ORDER BY data->>'status'",
            (operation,),
        )
        return [_load(r[0]) for r in cur.fetchall()]


def _insert_if_free(conn: Connection[Any], key: str, operation: dict[str, object], *, commit: bool) -> bool:
    """Insert the row when nobody holds the key; whether this caller won it."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO devorg_operations (operation_key, data) VALUES (%s, %s) "
            "ON CONFLICT (operation_key) DO NOTHING",
            (key, _dump(operation)),
        )
        won = cur.rowcount == 1
    if won and commit:
        conn.commit()
    return won


def _key_of(operation: dict[str, object], action: str) -> str:
    """The operation's key; an operation without one cannot be kept."""
    key = str(operation.get("operation_key") or "")
    if not key:
        msg = f"operation has no operation_key; cannot {action} it"
        raise ValueError(msg)
    return key


def _token_of(operation: dict[str, object]) -> str:
    """The token that says which caller holds a claim, empty when it has none."""
    return str(operation.get("token") or "")


def _is_stale_lease(operation: dict[str, object]) -> bool:
    """Whether a stored claim is old enough to be a dead delivery's lease.

    Only a ``pending`` ``start`` claim is ever stale: a finished
    operation's row is inert and must not be silently overwritten. The
    age is decided from the claim's own ``claimed_at`` timestamp; a claim
    without one (written before the TTL existed) is not assumed stale.
    """
    if str(operation.get("status") or "") != "pending":
        return False
    if str(operation.get("operation") or "") != "start":
        return False
    claimed = operation.get("claimed_at")
    if not isinstance(claimed, str):
        return False
    try:
        claimed_at = datetime.fromisoformat(claimed)
    except ValueError:
        return False
    if claimed_at.tzinfo is None:
        claimed_at = claimed_at.replace(tzinfo=UTC)
    age = (datetime.now(UTC) - claimed_at).total_seconds()
    return age > _LEASE_TTL_S


def _dump(operation: dict[str, object]) -> str:
    """An operation (a plain dict) as its JSONB representation."""
    return json.dumps(operation, default=str)


def _load(data: object) -> dict[str, object]:
    """Rebuild an operation from its JSONB representation."""
    return dict(data) if isinstance(data, dict) else {}
