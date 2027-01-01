"""The ssh nodes' lanes in ``dev-org top``, beside the loop's own (issue #1729).

Each ``kind = "ssh"`` node in the settings becomes one more machine row, named
by the node. A running delivery the trace's latest ``node.started`` sent to a
node is shown on that node's row, not on this machine's.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from dev_org.entries.tui.world import Machine

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from dev_org.entries.tui.world import World


@dataclass(frozen=True)
class NodeRow:
    """One ssh node as the view needs it: its name and its lanes."""

    name: str
    lanes: int


def configured(settings: Mapping[str, Any]) -> list[NodeRow]:
    """The ``kind = "ssh"`` nodes of the settings' ``[nodes]`` table, in order."""
    table = settings.get("nodes")
    if not isinstance(table, dict):
        return []
    rows = [(name, raw) for name, raw in table.items() if isinstance(raw, dict) and raw.get("kind") == "ssh"]
    return [NodeRow(name, int(raw.get("lanes", 1))) for name, raw in rows]


def node_of(records: Iterable[dict[str, object]]) -> dict[int, str]:
    """Issue number -> the node its latest ``node.started`` sent it to."""
    found: dict[int, str] = {}
    for record in records:
        if record.get("event_type") != "node.started":
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict):
            continue
        issue = str(payload.get("issue") or "")
        if issue.isdigit():
            found[int(issue)] = str(payload.get("node") or "")
    return found


def add_nodes(world: World, records: list[dict[str, object]], nodes: Iterable[NodeRow]) -> World:
    """Add a row per ssh node and move its running deliveries onto it."""
    sent = node_of(records)
    for node in nodes:
        on_node = [s for s in world.sessions if sent.get(s.issue) == node.name]
        for session in on_node:
            session.machine = node.name
        world.machines.append(Machine("hub", node.name, node.lanes, busy=len(on_node)))
        hub = world.machines[0]
        hub.busy = max(hub.busy - len(on_node), 0)
    return world


__all__ = ["NodeRow", "add_nodes", "configured", "node_of"]
