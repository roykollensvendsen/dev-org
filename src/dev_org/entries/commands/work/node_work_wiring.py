"""Hand the loop's other machines and their lanes to node work (issue #3551).

It reads the settings and asks ``dev_org.service.hosts.machines_choice``, which picks the
adapters behind the core's machines door, for the machines they name and the
lanes on them (issue #3532). ``node_work.with_nodes`` knows only what they offer.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.entries.commands.work import node_work
from dev_org.service import settings
from dev_org.service.hosts.machines_choice import lanes_running, other_machines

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
    """The loop's ``deliver`` with the settings' other machines' lanes added, and the lane count."""
    nodes = other_machines(node_work.settings_table(settings_file or settings.PROJECT_SETTINGS_FILE))
    return node_work.with_nodes(
        deliver,
        local_lanes=local_lanes,
        on_event=on_event,
        nodes=nodes,
        build_lanes=lanes_running(command),
    )


__all__ = ["with_nodes"]
