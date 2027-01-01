"""Since when the stored tasks and the board have agreed, from the diff records (issue #4616).

Each look at the board writes one ``backlog.diffed`` record with how many
tasks were compared and how many differ, or a ``backlog.diff_failed`` record
when the comparison could not be made (issue #4558). Nothing read them, so
nobody could tell whether the agreement had lasted an hour or a week. This
module reads those records and names when the current run of agreeing looks
began: the oldest agreeing look of the run, where a look with a difference, a
failed comparison, or a silence of more than a day ends the run.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.board.store.task_diff import DIFF_FAILED, DIFFED
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

#: A silence this long with no comparison ends an agreement run (issue #4616).
DEFAULT_GAP = timedelta(hours=24)

__all__ = ["DEFAULT_GAP", "agreed_since", "agreed_since_from_trace", "last_agreed", "last_agreed_from_trace"]


def agreed_since_from_trace(trace: Path | None = None) -> datetime | None:
    """The agreement time from the loop's trace, or None for no agreement.

    ``trace`` is the follow trace; when omitted, the config folder's own is
    read, as the other reading commands read it. The trace's records are the
    same ones :func:`agreed_since` reads; a missing or unreadable trace has no
    records, so it counts as no agreement (issue #4616).
    """
    records = _read_records(trace or forms.config_dir() / "follow.jsonl")
    return agreed_since(records, now=datetime.now(UTC))


def last_agreed_from_trace(trace: Path | None = None) -> datetime | None:
    """The newest proof from the loop's trace that the stored copy was right (issue #5251).

    Reads the same trace as :func:`agreed_since_from_trace`; see :func:`last_agreed`.
    """
    return last_agreed(_read_records(trace or forms.config_dir() / "follow.jsonl"))


def last_agreed(records: Iterable[Mapping[str, object]]) -> datetime | None:
    """When the newest finished comparison found no difference, or None.

    A failed comparison proves nothing either way, so it is passed over: it is
    what a look writes when GitHub is down. A comparison that found a
    difference is the newest word on the copy, so it leaves no proof.
    """
    finished = [record for record in records if str(record.get("event_type")) == DIFFED]
    looks = sorted(_comparisons(finished), key=lambda look: look.at, reverse=True)
    if not looks or not looks[0].agreeing:
        return None
    return looks[0].at


def _read_records(trace: Path) -> list[Mapping[str, object]]:
    """The trace's comparison records; a broken line is skipped.

    The trace holds hundreds of megabytes, nearly all of it other records, so
    it is read line by line and only a line that names a comparison is parsed.
    """
    try:
        with trace.open(encoding="utf-8", errors="replace") as lines:
            named = [line for line in lines if DIFFED in line or DIFF_FAILED in line]
    except OSError:
        return []
    records: list[Mapping[str, object]] = []
    for line in named:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def agreed_since(
    records: Iterable[Mapping[str, object]], *, now: datetime, gap: timedelta = DEFAULT_GAP
) -> datetime | None:
    """When the current run of agreeing comparisons began, or None for no agreement.

    Only the two comparison kinds among ``records`` are read. The run begins
    at the oldest agreeing look after the last reset (a differing look, a
    failed comparison, or a silence longer than ``gap``). The silence from the
    newest look until ``now`` counts too, so a loop that stopped comparing
    keeps no old agreement alive.
    """
    since: datetime | None = None
    later = now
    for look in sorted(_comparisons(records), key=lambda look: look.at, reverse=True):
        if later - look.at > gap or not look.agreeing:
            break
        since = later = look.at
    return since


@dataclass(frozen=True)
class _Comparison:
    """One comparison record: when it happened, and whether it found no difference."""

    at: datetime
    agreeing: bool


def _comparisons(records: Iterable[Mapping[str, object]]) -> list[_Comparison]:
    """Each readable comparison record as a ``_Comparison``; the rest are skipped."""
    found: list[_Comparison] = []
    for record in records:
        if not _is_comparison(record):
            continue
        at = _moment(record)
        if at is None:
            continue
        found.append(_Comparison(at, _agreeing(record)))
    return found


def _is_comparison(record: Mapping[str, object]) -> bool:
    """Whether ``record`` is one of the two comparison records."""
    return str(record.get("event_type")) in (DIFFED, DIFF_FAILED)


def _agreeing(record: Mapping[str, object]) -> bool:
    """Whether a comparison record found no difference; a failed one never agrees."""
    if str(record.get("event_type")) == DIFF_FAILED:
        return False
    payload = record.get("payload")
    if not isinstance(payload, Mapping):
        return False
    differ = payload.get("differ")
    return isinstance(differ, int) and differ == 0


def _moment(record: Mapping[str, object]) -> datetime | None:
    """The time a comparison record happened, or None when it cannot be read."""
    value = record.get("occurred_at")
    if not value:
        return None
    try:
        at = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)
