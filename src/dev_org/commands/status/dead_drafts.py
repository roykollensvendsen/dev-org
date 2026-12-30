"""The lines ``status`` prints for drafts the merge pass closed because their issue was closed (BOARD-R51).

An open pull request of dev-org's own whose issue is closed is one of the four
faults every look must find and ``dev-org status`` must list (issue #6120).
The merge pass repairs it at once and writes ``merge.dead_draft_closed`` to
the trace, so the overview names each such repair of the last day beside the
pull request and its issue.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: The trace event the merge pass writes when it closes a dead draft.
CLOSED_EVENT = "merge.dead_draft_closed"

#: How long a repair stays listed in the overview.
SHOWN_FOR = timedelta(days=1)


def dead_draft_lines(records: Iterable[Mapping[str, object]], now: datetime) -> list[str]:
    """A count line, then one line per dead draft closed in the last day; nothing when there is none."""
    rows = [_row(record) for record in records if _recent_closing(record, now)]
    if not rows:
        return []
    return [f"CLOSED ON A CLOSED ISSUE {len(rows)}", *rows]


def _recent_closing(record: Mapping[str, object], now: datetime) -> bool:
    """Whether one trace record is a dead draft closed within the last day."""
    if record.get("event_type") != CLOSED_EVENT:
        return False
    try:
        at = datetime.fromisoformat(str(record.get("occurred_at")))
    except ValueError:
        return False
    return now - at <= SHOWN_FOR


def _row(record: Mapping[str, object]) -> str:
    """One closed draft, naming the pull request and its closed issue."""
    payload = record.get("payload")
    facts = payload if isinstance(payload, dict) else {}
    return f"  PR #{facts.get('pr')} closed: its issue #{facts.get('issue')} is closed"


__all__ = ["CLOSED_EVENT", "SHOWN_FOR", "dead_draft_lines"]
