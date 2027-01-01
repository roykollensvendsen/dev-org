"""The ``dev-org.event.v1`` shape as data, for the test that it only grows (LOG-R22)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.observe.log.log.field_checks import payload_field_type
from dev_org.core.observe.log.log.schema import _RECORD_FIELDS, SCHEMA, _conditional, _required
from dev_org.core.observe.log.log_catalogue import EVENT_CATALOGUE

if TYPE_CHECKING:
    from collections.abc import Sequence


def _typed(fields: Sequence[str]) -> dict[str, str]:
    """Each field's name with the type it is checked as."""
    return {name: payload_field_type(name) for name in fields}


def event_schema() -> dict[str, object]:
    """The record's fields, every event and its typed required payload fields."""
    events = {
        name: {
            "required": _typed(_required(name)),
            "conditional": {outcome: _typed(fields) for outcome, fields in _conditional(name).items()},
        }
        for name in sorted(EVENT_CATALOGUE)
    }
    return {"schema": SCHEMA, "record_fields": sorted(_RECORD_FIELDS), "events": events}
