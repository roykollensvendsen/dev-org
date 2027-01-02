"""The event types ``dev-org status`` reads from the trace, and nothing else (issue #6718).

The trace passes 600 MB. Status streams only the records of these types, so it
holds a few hundred records instead of every one. A reader of the overview's
``trace_records`` that needs another type adds it here.
"""

from __future__ import annotations

from dev_org.core.board.issues import status_door
from dev_org.core.observe.views.views.needs import STALL_CLEARS, STALL_OPENS, STALL_RELIEVED
from dev_org.entries.commands.status.dead_drafts import CLOSED_EVENT
from dev_org.entries.commands.status.main_checks_line import STALE_EVENT
from dev_org.entries.commands.status.merged_today import MERGED_EVENT

#: A loop's start, pause and end: the standing refusal, the full disk, and the run every pick was refused in.
_LOOP = frozenset({"loop.started", "loop.paused", "loop.resumed", "loop.stopping", "loop.stopped"})

#: A pick and its refusal: the refused deliveries and the every-pick-refused hint.
_PICKS = frozenset({"loop.picked", "delivery.started", "delivery.refused", "loop.failed"})

#: Every event type the status overview reads from its trace records. The FLOW row's types are
#: asked for in the same read, so the in-memory index already holds them when that row reads
#: the trace, and the 600 MB trace is scanned once, not twice (issue #6750).
STATUS_KINDS = (
    _LOOP
    | _PICKS
    | status_door.FLOW_KINDS
    | {STALL_OPENS, STALL_CLEARS, STALL_RELIEVED, CLOSED_EVENT, MERGED_EVENT, STALE_EVENT}
)

__all__ = ["STATUS_KINDS"]
