"""Mask every secret in a record before the store writes it (LOG-R31).

A record's payload, text and detail lines may carry words a provider sent
back, and a provider can echo a key or token there. Records are never
rewritten, so the secret is masked on the way in, not when it is shown:
whatever sits under a secret key, and any secret shape in a text, becomes
``[REDACTED]``. A record that holds no secret comes back unchanged.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, cast

from dev_org.foundation.support.redaction import redact

if TYPE_CHECKING:
    from dev_org.core.observe.log.log.schema import LogRecord


def masked(record: LogRecord) -> LogRecord:
    """The record with every secret in its payload, text and details masked."""
    payload = cast("dict[str, object]", redact(record.payload))
    text = cast("str", redact(record.text))
    details = tuple(cast("list[str]", redact(list(record.details))))
    if (payload, text, details) == (record.payload, record.text, record.details):
        return record
    return dataclasses.replace(record, payload=payload, text=text, details=details)
