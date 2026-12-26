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
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.task_diff import DIFF_FAILED, DIFFED
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

#: A silence this long with no comparison ends an agreement run (issue #4616).
DEFAULT_GAP = timedelta(hours=24)

__all__ = ["DEFAULT_GAP", "agreed_since", "agreed_since_from_trace"]


def agreed_since_from_trace(trace: Path | None = None) -> datetime | None:
    """The agreement time from the loop's trace, or None for no agreement.

    ``trace`` is the follow trace; when omitted, the config folder's own is
    read, as the other reading commands read it. The trace's records are the
    same ones :func:`agreed_since` reads; a missing or unreadable trace has no
    records, so it counts as no agreement (issue #4616).
    """
    return agreed_since(_read_records(trace or forms.config_dir() / "follow.jsonl"))


def _read_records(trace: Path) -> list[Mapping[str, object]]:
    """The trace's records, one JSON object a line; a broken line is skipped."""
    try:
        lines = trace.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    records: list[Mapping[str, object]] = []
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def agreed_since(
    records: Iterable[Mapping[str, object]], *, gap: timedelta = DEFAULT_GAP
) -> datetime | None:
    """When the current run of agreeing comparisons began, or None for no agreement.

    ``records`` are the trace's records, whole; only the two comparison kinds
    are read. The run begins at the oldest agreeing look after the last reset
    (a differing look, a failed comparison, or a gap longer than ``gap``). None
    when there is no agreeing run: no records at all, or a newest record that
    shows a difference or a failed comparison.
    """
    looks = sorted(_comparisons(records), key=lambda look: look.at)
    if not looks:
        return None
    if not looks[-1].agreeing:
        return None
    since = looks[-1].at
    for look in reversed(looks[:-1]):
        if since - look.at > gap or not look.agreeing:
            break
        since = look.at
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
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None
