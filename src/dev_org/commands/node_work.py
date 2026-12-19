"""Give the running loop the lanes of the settings' ssh nodes (issue #1729).

``dev-org work --loop`` keeps the pick and the lease on this machine. When
the settings name ``kind = "ssh"`` nodes, its ``deliver`` is wrapped so the
loop's own lanes fill first and then each reachable node's, and a node's
delivery runs ``dev-org deliver`` in that node's checkout over ssh.
"""

from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING, Any

from dev_org import settings
from dev_org.agents.ssh_lanes import NodeLanes
from dev_org.agents.ssh_node import ssh_nodes

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: What a node runs for one delivery: the worktree, the engine, the local checks and the push.
REMOTE_DELIVERY = 'uv run dev-org deliver "$DEV_ORG_ISSUE" --wait'


def _settings_table(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError:
        return {}


def with_nodes(
    deliver: Callable[[Any], object],
    *,
    local_lanes: int,
    on_event: Callable[[str, dict[str, object]], None],
    settings_file: Path | None = None,
    command: str = REMOTE_DELIVERY,
) -> tuple[Callable[[Any], object], int]:
    """The loop's ``deliver`` with the nodes' lanes added, and how many lanes it now has.

    Without ssh nodes in the settings the loop's own ``deliver`` comes back unchanged.
    """
    nodes = ssh_nodes(_settings_table(settings_file or settings.PROJECT_SETTINGS_FILE))
    if not any(node.lanes for node in nodes):
        return deliver, local_lanes
    lanes = NodeLanes(
        local=deliver,
        local_lanes=local_lanes,
        nodes=nodes,
        command=command,
        on_event=on_event,
    )
    return lanes, lanes.lanes


__all__ = ["REMOTE_DELIVERY", "with_nodes"]
