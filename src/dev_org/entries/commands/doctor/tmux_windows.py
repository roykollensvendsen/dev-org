"""The doctor's warning when the ``devorg`` session holds too many delivery windows (issue #5119).

On 27.12 the session held 1796 delivery windows, each with an idle shell,
about 13 GB, and nothing said so. No more deliveries run at once than there
are lanes, so more windows than lanes means windows were left behind.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.entries.commands.check import check_workers
from dev_org.model.machines import hub_checks

if TYPE_CHECKING:
    from dev_org.core.run.sessions.tmux import TmuxSessions


def leftover_windows_row(service_bound: TmuxSessions) -> hub_checks.Check | None:
    """A ``tmux`` note naming the count when the delivery windows outnumber the lanes, else None."""
    count = service_bound.delivery_window_count()
    allowed = check_workers.loop_lanes()
    if count <= allowed:
        return None
    return hub_checks.Check(
        "tmux",
        "note",
        f"the devorg session holds {count} delivery windows, more than the {allowed} lanes",
        fix="the loop closes every window without a live delivery on its next pass; to do it now:",
        command="dev-org attach",
    )
