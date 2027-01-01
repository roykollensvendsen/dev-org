"""Durable operations journal: intent survives a restart (A39).

Implements the restart-recovery half of issue #91: the gateway's
``OperationJournal`` lives in memory, so after a crash a recorded external
operation (a branch pushed, a PR opened) is gone, and a retry could open a
duplicate. This journal persists the same surface — ``record``, ``get``,
``recorded`` — into the PostgreSQL store, so the intent is found again
after a restart and the gateway's idempotency (A01) has a durable basis.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from decimal import Decimal

    from dev_org.foundation.state.pg.pg_store import PostgresStore
    from dev_org.foundation.state.store import JournalStore


class StoreOperationJournal:
    """The journal surface (``record``, ``get``, ``recorded``) over any store.

    Any store that keeps the journal (:class:`JournalStore`, the in-memory one
    and the PostgreSQL one alike) backs it, so the store contract suite proves
    both stores give the same answers (issue #291).
    """

    def __init__(self, *, store: JournalStore) -> None:
        """Bind the journal to a store that keeps it."""
        self.store = store

    def record(self, operation: object) -> None:
        """Record the intent before the call is made."""
        self.store.save_operation(_as_dict(operation))

    def get(self, operation_key: str) -> dict[str, object] | None:
        """Return the recorded operation for a key, or None."""
        return self.store.get_operation(operation_key)

    def recorded(self, operation: str) -> list[dict[str, object]]:
        """Return every recorded operation of a given kind."""
        return self.store.operations_of(operation)


class PostgresOperationJournal:
    """The operations journal, persisted in the PostgreSQL store.

    ``record`` stores the intent before an external call; ``get`` finds it
    again by its stable operation key after a restart; ``recorded`` lists
    the operations of one kind. The in-memory ``OperationJournal`` and this
    share the same surface, so a gateway can swap one for the other.
    """

    def __init__(self, *, store: PostgresStore) -> None:
        """Bind the journal to the durable store."""
        self.store = store
        self._journal = StoreOperationJournal(store=store)

    def record(self, operation: object) -> None:
        """Record the intent before the call is made (durably)."""
        self._journal.record(operation)

    def get(self, operation_key: str) -> dict[str, object] | None:
        """Return the recorded operation for a key, or None."""
        return self._journal.get(operation_key)

    def recorded(self, operation: str) -> list[dict[str, object]]:
        """Return every recorded operation of a given kind, in order."""
        return self._journal.recorded(operation)

    def claim(self, operation: dict[str, object]) -> bool:
        """Acquire a durable lease on the operation's key (issue #168).

        ``claim`` is the delivery entry's gate: exactly one concurrent or
        restarted worker wins it for an issue, so a second delivery never
        starts. A retry by the same holder (same ``token``) re-finds its own
        lease; a different ``token`` is refused.
        """
        return self.store.try_claim_operation(operation)

    def holds(self, operation_key: str, token: str) -> bool:
        """True while this run still holds the lease for a key.

        Ownership of external actions is decided by this durable lease: the
        gateway refuses an action once a restart or another worker holds the
        current claim (the actor no longer owns the reservation).
        """
        existing = self.get(operation_key)
        return existing is not None and str(existing.get("token") or "") == token

    def reserve_within_cap(
        self, operation: dict[str, object], *, cap: Decimal
    ) -> tuple[dict[str, object] | None, Decimal]:
        """Record a charge only while its day's total stays within ``cap``.

        Check and record are one step in the database, so two processes
        sharing this journal share the cap (issue #345). Returns the stored
        row, or ``None`` when refused, and the day's total before the charge.
        """
        return self.store.reserve_within_cap(operation, cap=cap)

    def release(self, operation_key: str) -> None:
        """Release a durable lease so a genuinely new delivery can retry."""
        self.store.release_operation(operation_key)


def _as_dict(operation: object) -> dict[str, object]:
    """An ExternalOperation as a plain dict for the durable journal."""
    if isinstance(operation, dict):
        return operation
    # The gateway's ExternalOperation dataclass exposes its fields directly.
    return {
        name: getattr(operation, name)
        for name in ("operation_key", "actor", "operation", "payload", "status", "external_ref")
        if hasattr(operation, name)
    }


__all__ = ["PostgresOperationJournal", "StoreOperationJournal"]
