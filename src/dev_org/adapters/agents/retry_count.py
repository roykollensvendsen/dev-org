"""How many retried model calls one engine session needed (LOG-R25, t-GH-834).

A flaky provider can make an engine retry a model call several times before
it works. The session then looks normal and the cost of the flakiness stays
hidden. This module counts each retry notice the engine sends during a
session, so the adapter can report the count in its ``SessionUsage`` and the
core journals it with the session's ``session.usage`` record.

A retry that works is no failure: counting never raises and never changes
the session. Only a call that gives up reaches the delivery, as the existing
``EngineError``.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass

#: The words that mark a session update as a retried call.
_RETRY_MARKERS = ("retry", "retrying")


def _field(update: object, *names: str) -> object:
    """The first of ``names`` the update carries, as a key or an attribute."""
    for name in names:
        value = update.get(name) if isinstance(update, Mapping) else getattr(update, name, None)
        if value is not None:
            return value
    return None


def is_retry_notice(update: object) -> bool:
    """Whether one engine session update says a model call is being retried.

    The update's kind (``session_update``) or its ``status`` naming a retry
    counts, as does a ``retry`` entry in its metadata. Anything unreadable
    counts as no retry, so reading an update never raises.
    """
    with suppress(Exception):
        for value in (_field(update, "session_update", "sessionUpdate"), _field(update, "status")):
            if isinstance(value, str) and value.lower() in _RETRY_MARKERS:
                return True
        meta = _field(update, "field_meta", "_meta")
        return isinstance(meta, Mapping) and "retry" in meta
    return False


@dataclass
class RetryCount:
    """The retried calls one engine session has needed so far."""

    retries: int = 0

    def note(self, update: object) -> None:
        """Count one session update when it is a retry notice."""
        if is_retry_notice(update):
            self.retries += 1


class RetryCounting:
    """An ACP client part that counts the retry notices of its session."""

    def __init__(self, count: RetryCount | None = None) -> None:
        """Count into ``count``, the adapter's own, or into a fresh one."""
        self.retry_count = count if count is not None else RetryCount()

    async def session_update(self, session_id: str, update: object, **kwargs: object) -> None:
        """Count a retry notice; every other update stays unused, as before."""
        del session_id, kwargs  # the ACP signature; only the update is read
        self.retry_count.note(update)
