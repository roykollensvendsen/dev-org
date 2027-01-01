"""Send some of the loop's deliveries to ssh nodes (issue #1729).

The loop keeps the pick and the lease. This wrapper sits where the loop
calls ``deliver``: it fills the loop's own lanes first, then each reachable
node's lanes, and runs a node's delivery there over ssh. A node that does not
answer is handed back as ``node.lost`` so its issue can be picked again.
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from dev_org.adapters.agents.ssh.node import LOCAL, NODE_LOST, SshNode, handed_back, plan_lanes, reachable

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

#: How long one remote delivery may run before ssh is ended.
REMOTE_DELIVERY_TIMEOUT_S = 3 * 60 * 60

#: The exit code ssh itself gives when the connection is lost.
SSH_LOST = 255


class NodeLostError(RuntimeError):
    """The node a delivery was sent to stopped answering."""


def remote_line(node: SshNode, issue: str, command: str) -> list[str]:
    """The ssh line that runs one delivery's command in the node's checkout."""
    ssh_bin = shutil.which("ssh") or "ssh"
    script = f"export DEV_ORG_ISSUE={shlex.quote(issue)}; cd {node.checkout} && {command}"
    return [ssh_bin, "-o", "BatchMode=yes", node.host, script]


class _Issue(Protocol):
    @property
    def external_id(self) -> str: ...


@dataclass
class NodeLanes:
    """A ``deliver`` for the loop that also runs on ssh nodes."""

    local: Callable[[Any], object]
    local_lanes: int
    nodes: Sequence[SshNode]
    command: str
    on_event: Callable[[str, dict[str, object]], None] = lambda _t, _p: None
    is_reachable: Callable[[SshNode], bool] = reachable
    run: Callable[..., Any] = subprocess.run
    _lock: threading.Lock = field(default_factory=threading.Lock)
    running: dict[str, str] = field(default_factory=dict)

    @property
    def lanes(self) -> int:
        """Every lane the loop may run at once: its own and the nodes'."""
        return self.local_lanes + sum(node.lanes for node in self.nodes)

    def busy(self) -> dict[str, int]:
        """The running deliveries per machine, for the lane plan and ``dev-org top``."""
        counts: dict[str, int] = {}
        for where in self.running.values():
            counts[where] = counts.get(where, 0) + 1
        return counts

    def _place(self, issue: str) -> str:
        with self._lock:
            plan = plan_lanes(
                local_lanes=self.local_lanes,
                busy=self.busy(),
                nodes=self.nodes,
                is_reachable=self.is_reachable,
            )
            for event in handed_back(self.running, plan.lost):
                self.running.pop(event["issue"], None)
                self.on_event(NODE_LOST, dict(event))
            where = plan.free[0] if plan.free else LOCAL
            self.running[issue] = where
            return where

    def __call__(self, chosen: _Issue) -> object:
        """Run ``chosen`` on the first free lane: local first, then each node."""
        issue = str(chosen.external_id)
        where = self._place(issue)
        try:
            if where == LOCAL:
                return self.local(chosen)
            node = next(n for n in self.nodes if n.name == where)
            return self._run_remote(node, issue)
        finally:
            with self._lock:
                self.running.pop(issue, None)

    def _run_remote(self, node: SshNode, issue: str) -> dict[str, object]:
        self.on_event("node.started", {"issue": issue, "node": node.name})
        try:
            done = self.run(
                remote_line(node, issue, self.command),
                capture_output=True,
                text=True,
                timeout=REMOTE_DELIVERY_TIMEOUT_S,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as error:
            self.on_event(NODE_LOST, {"issue": issue, "node": node.name})
            msg = f"node {node.name} was lost: {error}"
            raise NodeLostError(msg) from error
        if done.returncode == SSH_LOST:
            self.on_event(NODE_LOST, {"issue": issue, "node": node.name})
            msg = f"node {node.name} was lost: {done.stderr.strip()}"
            raise NodeLostError(msg)
        if done.returncode != 0:
            msg = f"delivery on {node.name} failed: {(done.stderr or done.stdout).strip()[-400:]}"
            raise RuntimeError(msg)
        return {"node": node.name, "output": done.stdout.strip()}


__all__ = ["REMOTE_DELIVERY_TIMEOUT_S", "NodeLanes", "NodeLostError", "remote_line"]
