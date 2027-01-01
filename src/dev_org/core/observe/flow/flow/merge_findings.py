"""Merge-side findings for the flow diagnosis, with their age and records (issue #2202).

The merge pass's stalls (issue #1750) are read here for the diagnosis. Each
stall keeps the pull requests it names, and its evidence adds the stall's
age in minutes and the trace records that show it: the moment and kind of
every ``loop.merge`` record whose message names one of those pull requests.
The module only reads the records it is handed.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.merge_stalls import MergeStall, merge_stalls

if TYPE_CHECKING:
    from datetime import datetime

#: The most records one finding lists as its evidence; the oldest come first.
RECORDS_MAX = 12


def _names(record: Mapping[str, object], pr: str) -> bool:
    """Whether a ``loop.merge`` record's message names ``pr`` (written ``PR #12``)."""
    payload = record.get("payload")
    text = str(payload.get("pass") or "") if isinstance(payload, Mapping) else ""
    number = pr.removeprefix("PR #")
    return bool(re.search(rf"#{re.escape(number)}\b", text))


def _records(
    stall: MergeStall,
    merges: list[Mapping[str, object]],
    moment: Callable[[Mapping[str, object]], datetime | None],
) -> list[dict[str, str]]:
    shown = [r for r in merges if any(_names(r, pr) for pr in stall.subjects)]
    return [
        {"occurred_at": at.isoformat(), "event_type": str(r.get("event_type"))}
        for r in shown[:RECORDS_MAX]
        if (at := moment(r)) is not None
    ]


def merge_findings(
    window: Iterable[Mapping[str, object]],
    *,
    until: datetime,
    moment: Callable[[Mapping[str, object]], datetime | None],
) -> list[MergeStall]:
    """The merge pass's stalls in one window, each naming its PRs, its age and its records."""
    records = list(window)
    merges = sorted(
        (r for r in records if r.get("event_type") == "loop.merge" and moment(r) is not None),
        key=lambda r: moment(r) or until,
    )
    return [
        replace(
            stall,
            evidence={
                **stall.evidence,
                "age_minutes": stall.minutes,
                "records": _records(stall, merges, moment),
            },
        )
        for stall in merge_stalls(records, until=until, moment=moment)
    ]


__all__ = ["RECORDS_MAX", "merge_findings"]
