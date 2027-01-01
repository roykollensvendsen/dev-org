"""The doctor's note on an engine whose provider account is empty (issue #5262).

The loop journals ``engine.out_of_credit`` when a delivery ends with the
provider refusing an empty account, and ``engine.credit_back`` when its
hourly probe succeeds. This note reads both from the follow trace and
names each engine still out of credit and since when. Topping up is the
owner's decision, so it is a note, never a missing check.
"""

from __future__ import annotations

from dev_org.core.board.loop.board_loop.out_of_credit import empty_engines
from dev_org.entries.commands.doctor.checks import Row
from dev_org.service import settings
from dev_org.service.loop import service


def credit_note() -> Row | None:
    """A note naming every engine out of credit and since when, else None."""
    empty = empty_engines(service.read_trace_records(settings.CONFIG_DIR / "follow.jsonl"))
    if not empty:
        return None
    found = "; ".join(f"{engine} is out of credit since {since}" for engine, since in empty.items())
    return Row("credit", "note", found, fix="top up at the provider; the loop probes the engine hourly")


__all__ = ["credit_note"]
