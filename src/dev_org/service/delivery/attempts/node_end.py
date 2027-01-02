"""When an attempt on a rented node ends, its engine there ends too (DEL-R57, issue #6838).

Each ending asks the node to end the engine and keeps the node's answer in the
attempt's record, under ``node_end``. An attempt that ended without a
confirmed end, because the node did not answer or because ``dev-org stop``
ended it, is asked for again at each look, until the node answers or the
attempt's record is gone.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.adapters.agents.remote_engine import build_remote_stop_line
from dev_org.adapters.machines.providers.node_engine_end import (
    CONFIRMED,
    NodeEngines,
    SSHNodeEngines,
    end_engine_on_node,
)

if TYPE_CHECKING:
    from dev_org.service.delivery.attempts.steps import SeamedLook

#: The phases of an attempt that has ended, however it ended.
ENDED_PHASES = frozenset({"checking", "done", "stopped"})

#: The node an attempt runs on when none is named: the hub itself.
LOCAL = "local"


def _engines(look: SeamedLook) -> NodeEngines:
    """What ends an engine on a node: the seams' own, else ssh with the remote engine's stop line."""
    given: NodeEngines | None = look.seams.node_engines
    return given if given is not None else SSHNodeEngines(lambda issue: build_remote_stop_line(issue=issue))


def _node_of(state: dict[str, Any], look: SeamedLook) -> str:
    """The node the attempt ran on: its record's, else the look's."""
    return str(state.get("node") or look.node or LOCAL)


def end_on_node(number: str, state: dict[str, Any], look: SeamedLook, *, reason: str) -> None:
    """Ask the attempt's node to end its engine, and keep the answer; nothing on the hub itself."""
    node = _node_of(state, look)
    if node == LOCAL:
        return
    ended = end_engine_on_node(_engines(look), node, number, reason)
    state["node_end"] = ended.as_record()
    look.found.append(f"#{number} engine on {node}: {ended.outcome}")


def _needs_end(state: dict[str, Any]) -> bool:
    """Whether an ended attempt on a rented node has no confirmed end of its engine yet.

    Only the node the attempt's own record names counts, so an older attempt
    with no node is never taken for one on the node this look names.
    """
    if str(state.get("node") or LOCAL) == LOCAL or state.get("phase") not in ENDED_PHASES:
        return False
    record = state.get("node_end")
    return not isinstance(record, dict) or record.get("outcome") != CONFIRMED


def end_unconfirmed(attempts: dict[str, dict[str, Any]], look: SeamedLook) -> None:
    """At each look, ask again for each ended attempt whose engine end the node has not confirmed."""
    for number, state in attempts.items():
        if _needs_end(state):
            end_on_node(number, state, look, reason="ended earlier")


__all__ = ["ENDED_PHASES", "end_on_node", "end_unconfirmed"]
