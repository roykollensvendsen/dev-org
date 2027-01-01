"""Give the running loop the lanes of other machines (issue #1729, issue #3551).

``dev-org work --loop`` keeps the pick and the lease on this machine. When
the settings name other machines with lanes, its ``deliver`` is wrapped so
the loop's own lanes fill first and then each reachable machine's.

This command knows only what a machine and a set of lanes must offer, as the
core's machines door names it; ``dev_org.service.hosts.machines_choice`` picks which lanes
they are, and ``node_work_wiring`` hands them in (issue #3532).
"""

from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from dev_org.model.machines.machines_door import BuildLanes, Machine

#: What a node runs for one delivery: the worktree, the engine, the local checks and the push.
REMOTE_DELIVERY = 'uv run dev-org deliver "$DEV_ORG_ISSUE" --wait'


def settings_table(path: Path) -> dict[str, Any]:
    """The settings file's tables, or none when it cannot be read."""
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError:
        return {}


def with_nodes[M: Machine, I](
    deliver: Callable[[I], object],
    *,
    local_lanes: int,
    on_event: Callable[[str, dict[str, object]], None],
    nodes: Sequence[M],
    build_lanes: BuildLanes[M, I],
) -> tuple[Callable[[I], object], int]:
    """The loop's ``deliver`` with the machines' lanes added, and how many lanes it now has.

    Without a machine that has lanes the loop's own ``deliver`` comes back unchanged.
    """
    if not any(node.lanes for node in nodes):
        return deliver, local_lanes
    lanes = build_lanes(
        local=deliver,
        local_lanes=local_lanes,
        nodes=nodes,
        on_event=on_event,
    )
    return lanes, lanes.lanes


__all__ = ["REMOTE_DELIVERY", "settings_table", "with_nodes"]
