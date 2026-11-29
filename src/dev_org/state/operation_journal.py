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
    from dev_org.state.pg_store import PostgresStore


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

    def record(self, operation: object) -> None:
        """Record the intent before the call is made (durably)."""
        self.store.save_operation(_as_dict(operation))

    def get(self, operation_key: str) -> dict[str, object] | None:
        """Return the recorded operation for a key, or None."""
        return self.store.get_operation(operation_key)

    def recorded(self, operation: str) -> list[dict[str, object]]:
        """Return every recorded operation of a given kind, in order."""
        return self.store.operations_of(operation)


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


__all__ = ["PostgresOperationJournal"]
