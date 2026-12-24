"""Choose ssh lanes for the loop's other machines (issue #3551).

The only place that knows the settings' ``kind = "ssh"`` nodes become
``NodeLanes``: it reads the nodes from the settings and hands them, with the
ssh lanes, to ``node_work.with_nodes``, which knows only what they offer.
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any

from dev_org import settings
from dev_org.agents.ssh_lanes import NodeLanes
from dev_org.agents.ssh_node import ssh_nodes
from dev_org.commands import node_work

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def with_nodes(
    deliver: Callable[[Any], object],
    *,
    local_lanes: int,
    on_event: Callable[[str, dict[str, object]], None],
    settings_file: Path | None = None,
    command: str = node_work.REMOTE_DELIVERY,
) -> tuple[Callable[[Any], object], int]:
    """The loop's ``deliver`` with the settings' ssh nodes' lanes added, and the lane count."""
    nodes = ssh_nodes(node_work.settings_table(settings_file or settings.PROJECT_SETTINGS_FILE))
    return node_work.with_nodes(
        deliver,
        local_lanes=local_lanes,
        on_event=on_event,
        nodes=nodes,
        build_lanes=partial(NodeLanes, command=command),
    )


__all__ = ["with_nodes"]
