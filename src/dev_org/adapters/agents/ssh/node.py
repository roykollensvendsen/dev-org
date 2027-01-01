"""Worker machines the one loop reaches over ssh (issue #1729).

The loop on the laptop keeps the pick, the lease and the merge. A node of
kind ``ssh`` in the settings only runs a delivery's engine session on a
second machine, through the existing ``SSHRemoteTransport``::

    [nodes.home]
    kind = "ssh"
    host = "home"          # an ssh host alias; the address stays off GitHub
    lanes = 1
    checkout = "~/dev-org"

This module reads those settings, probes each node (10 seconds at most),
plans which lanes get new work (local lanes first, then each reachable node),
names the deliveries a lost node must hand back as ``node.lost``, and writes
the ``Node:`` trailer that says which machine built a pull request.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: How long a node may take to answer ssh before it counts as lost.
PROBE_TIMEOUT_S = 10

#: The event a running delivery is handed back with when its node is lost.
NODE_LOST = "node.lost"

#: The name of the loop's own machine in plans and trailers.
LOCAL = "local"


class SshNodeError(ValueError):
    """A ``[nodes.<name>]`` entry that cannot be used as written."""


@dataclass(frozen=True)
class SshNode:
    """One ``kind = "ssh"`` node from the settings."""

    name: str
    host: str
    lanes: int
    checkout: str


def _node_from(name: str, raw: Mapping[str, Any]) -> SshNode:
    """One node entry, checked field by field."""
    host = str(raw.get("host") or "").strip()
    checkout = str(raw.get("checkout") or "").strip()
    lanes = raw.get("lanes", 1)
    if not host:
        msg = f"[nodes.{name}] needs a host (an ssh host alias)"
        raise SshNodeError(msg)
    if not checkout:
        msg = f"[nodes.{name}] needs a checkout (the repository folder on that machine)"
        raise SshNodeError(msg)
    if not isinstance(lanes, int) or isinstance(lanes, bool) or lanes < 0:
        msg = f"[nodes.{name}] lanes must be a whole number of 0 or more"
        raise SshNodeError(msg)
    return SshNode(name=name, host=host, lanes=lanes, checkout=checkout)


def ssh_nodes(settings: Mapping[str, Any]) -> list[SshNode]:
    """Every ``kind = "ssh"`` node in the settings' ``[nodes]`` table, in order."""
    table = settings.get("nodes") or {}
    if not isinstance(table, dict):
        msg = "[nodes] must be a table of named nodes"
        raise SshNodeError(msg)
    found = [(name, raw) for name, raw in table.items() if isinstance(raw, dict)]
    return [_node_from(name, raw) for name, raw in found if raw.get("kind") == "ssh"]


def probe_command(node: SshNode, ssh_bin: str = "ssh") -> list[str]:
    """The ssh line that asks a node to answer within the probe time."""
    return [
        ssh_bin,
        "-o",
        "BatchMode=yes",
        "-o",
        f"ConnectTimeout={PROBE_TIMEOUT_S}",
        node.host,
        "true",
    ]


def reachable(node: SshNode, *, run: Callable[..., Any] | None = None) -> bool:
    """Whether the node answers ssh within ``PROBE_TIMEOUT_S`` seconds."""
    runner: Callable[..., Any] = run or subprocess.run
    ssh_bin = shutil.which("ssh") or "ssh"
    try:
        done = runner(
            probe_command(node, ssh_bin),
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_S + 1,
            check=False,
        )
    except subprocess.TimeoutExpired, OSError:
        return False
    return bool(done.returncode == 0)


@dataclass(frozen=True)
class LanePlan:
    """Where the next deliveries go: a node name for each free lane, in order."""

    free: tuple[str, ...]
    lost: tuple[str, ...]


def plan_lanes(
    *,
    local_lanes: int,
    busy: Mapping[str, int],
    nodes: Iterable[SshNode],
    is_reachable: Callable[[SshNode], bool],
) -> LanePlan:
    """Fill the loop's own lanes first, then each reachable node's lanes.

    ``busy`` counts the running deliveries per node name (``local`` for the
    loop's own machine). A node that does not answer gets no new work and is
    named in ``lost``.
    """
    free = [LOCAL] * max(local_lanes - busy.get(LOCAL, 0), 0)
    lost: list[str] = []
    for node in nodes:
        if node.lanes == 0:
            continue
        if not is_reachable(node):
            lost.append(node.name)
            continue
        free.extend([node.name] * max(node.lanes - busy.get(node.name, 0), 0))
    return LanePlan(free=tuple(free), lost=tuple(lost))


def handed_back(running: Mapping[str, str], lost: Iterable[str]) -> list[dict[str, str]]:
    """The ``node.lost`` events for deliveries running on lost nodes.

    ``running`` maps an issue key to the node it runs on. Each event lets the
    loop release the lease so the issue can be picked again.
    """
    gone = set(lost)
    on_lost = [(issue, node) for issue, node in running.items() if node in gone]
    return [{"event": NODE_LOST, "issue": issue, "node": node} for issue, node in on_lost]


def node_trailer(node: str) -> str:
    """The commit and pull request trailer that names the building machine."""
    return f"Node: {node or LOCAL}"


def lane_rows(*, local_lanes: int, busy: Mapping[str, int], nodes: Iterable[SshNode]) -> list[str]:
    """One line per machine for ``dev-org top``: name, busy lanes, all lanes."""
    rows = [f"{LOCAL:<10} {busy.get(LOCAL, 0)}/{local_lanes} lanes"]
    rows.extend(f"{n.name:<10} {busy.get(n.name, 0)}/{n.lanes} lanes  ssh {n.host}" for n in nodes)
    return rows


__all__ = [
    "LOCAL",
    "NODE_LOST",
    "PROBE_TIMEOUT_S",
    "LanePlan",
    "SshNode",
    "SshNodeError",
    "handed_back",
    "lane_rows",
    "node_trailer",
    "plan_lanes",
    "probe_command",
    "reachable",
    "ssh_nodes",
]
