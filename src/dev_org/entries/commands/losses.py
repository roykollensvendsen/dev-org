"""``dev-org losses``: what stopped work over the last 14 days, by cause (issue #4500).

Reads the trace and prints each cause with its stops, the hours the work
stood still, the change since the 14 days before, and one example message.
``--json`` prints the same sum that the loop records daily as ``flow.losses``,
with each fixed cause's stops before and after its fix (issue #4502), as one
``dev-org.losses.v1`` object.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow import fix_effect, losses_daily
from dev_org.core.observe.flow.flow import losses as flow_losses
from dev_org.service.loop import service

if TYPE_CHECKING:
    import argparse
    from pathlib import Path


#: The trace file under the configuration folder.
_TRACE = "follow.jsonl"
#: The name of the printed shape (CLI-R35); the ``flow.losses`` record does not carry it.
SCHEMA = "dev-org.losses.v1"


def lines(summed: flow_losses.Losses) -> list[str]:
    """One line per cause, the most stops first, then the unknown share."""
    rows = [
        f"{c.stops:>5}  {c.hours:>8.1f} h  {c.stops - c.before:>+5}  {c.kind}: {c.shape}"
        for c in summed.causes
    ]
    share = f"{summed.total} stops; {summed.unknown_share:.0%} of no known cause"
    return ["stops     still  change  cause", *rows, "", share]


def summed(trace: Path, now: datetime | None = None) -> flow_losses.Losses:
    """The last 14 days' stops in ``trace`` by cause."""
    return flow_losses.losses(losses_daily.read_records(trace), now or datetime.now(UTC))


def as_json(trace: Path, now: datetime | None = None) -> dict[str, object]:
    """The sum as JSON, with the fixed causes and how many of the last fixes helped."""
    records = losses_daily.read_records(trace)
    found = flow_losses.losses(records, now or datetime.now(UTC))
    return {"schema": SCHEMA, **found.as_dict(), "fixed": fix_effect.summary(records)}


def losses(args: argparse.Namespace) -> int:
    """What stopped work over the last 14 days, by cause; ``--json`` prints the sum as JSON."""
    trace = service.CONFIG_DIR / _TRACE
    if getattr(args, "json", False):
        as_dict = as_json(trace, getattr(args, "now", None))
        sys.stdout.write(json.dumps(as_dict, ensure_ascii=False) + "\n")
        return 0
    found = summed(trace, getattr(args, "now", None))
    sys.stdout.write("\n".join(lines(found)) + "\n")
    return 0


__all__ = ["as_json", "lines", "losses", "summed"]
