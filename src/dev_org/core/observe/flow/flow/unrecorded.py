"""Pull requests that ended without a record of it, read from the merge passes (issue #3376).

The merge pass arms several pull requests but writes ``pr.merged`` only for
the one it remembers: on 22-23 December about four merges in ten had no such
record. Every pass does name each open pull request, in its ``loop.merge``
message. So one that later passes no longer name has ended: it merged when it
was armed, and was closed otherwise. The end is dated by the first pass that
leaves it out, which is a few minutes late.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

Dated = tuple["datetime", dict[str, object]]
#: One merge pass: when, and the pull requests it named.
Named = tuple["datetime", frozenset[str]]

QUEUE_LOOK = "loop.merge"
ARMED = "merge.armed"
OPENED = "pr.opened"
MERGED = "pr.merged"
#: Written by nothing but this module: a pull request that left the open list unmerged.
GONE = "pr.gone"
#: The records that already say how a pull request ended.
_RECORDED = (MERGED, "delivery.draft_closed", "merge.dead_draft_closed", "merge.superseded_closed")
_NUMBER = re.compile(r"#(\d+)")


def _field(record: dict[str, object], name: str) -> str:
    payload = record.get("payload")
    return str(payload.get(name) or "") if isinstance(payload, dict) else ""


def _kinds(dated: Sequence[Dated], kinds: tuple[str, ...]) -> list[Dated]:
    return [(at, record) for at, record in dated if record.get("event_type") in kinds]


def _first_without(opened: datetime, passes: Sequence[Named], pr: str) -> int:
    """The index of the first pass after ``pr`` left the open list; past the end while it is open.

    One no pass has named yet may have opened while the next pass was already
    under way, so that pass proves nothing and the one after it decides.
    """
    first = bisect_right(passes, opened, key=lambda one: one[0])
    named = [i for i in range(first, len(passes)) if pr in passes[i][1]]
    return named[-1] + 1 if named else first + 1


def unrecorded_ends(dated: Sequence[Dated]) -> list[Dated]:
    """The missing end records of ``dated``, which must be sorted by time."""
    looks = _kinds(dated, (QUEUE_LOOK,))
    passes = [(at, frozenset(_NUMBER.findall(_field(record, "pass")))) for at, record in looks]
    known = {_field(record, "pr") for _at, record in _kinds(dated, _RECORDED)}
    armed = {_field(record, "pr") for _at, record in _kinds(dated, (ARMED,))}
    ends: list[Dated] = []
    opened = {_field(record, "pr"): at for at, record in _kinds(dated, (OPENED,))}
    for pr, at in opened.items():
        after = len(passes) if pr in known else _first_without(at, passes, pr)
        if after >= len(passes):
            continue
        kind = MERGED if pr in armed else GONE
        ends.append((passes[after][0], {"event_type": kind, "payload": {"pr": pr}}))
    return ends


__all__ = ["ARMED", "GONE", "MERGED", "QUEUE_LOOK", "unrecorded_ends"]
