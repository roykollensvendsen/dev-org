"""End the engine on a rented node when its attempt ends (DEL-R57, issue #6838).

An attempt can end on the hub while its engine still runs on the node: out of
time, stopped or failed. The node then spends money on work nobody reads. The
hub asks the node to end that engine and keeps what the node answered. A node
that does not answer leaves the end not confirmed, and the next look asks again.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable

#: The end was confirmed: the node answered, and no engine of the attempt runs there.
CONFIRMED = "confirmed"
#: The node did not answer, so the end is asked for again at the next look.
NOT_CONFIRMED = "not_confirmed"

#: How long one request to end an engine may wait for the node.
END_TIMEOUT_S = 60

#: The exit code ssh gives when it cannot reach the node at all.
_SSH_UNREACHED = 255
#: The exit code ``pkill`` gives when no process matched: nothing was running.
_NOTHING_MATCHED = 1


class NodeUnreachableError(Exception):
    """The node did not answer a request to end its engine."""


class NodeEngines(Protocol):
    """What can end the engine of one issue's attempt on a named node."""

    def end_engine(self, node: str, issue: str) -> None:
        """End the issue's engine on the node; raise ``NodeUnreachableError`` when it does not answer."""
        ...


@dataclass(frozen=True)
class NodeEnd:
    """What the node answered to one request to end an engine."""

    node: str
    outcome: str
    why: str

    @property
    def confirmed(self) -> bool:
        """Whether the node confirmed that no engine of the attempt runs there."""
        return self.outcome == CONFIRMED

    def as_record(self) -> dict[str, str]:
        """The end as the attempt's record keeps it."""
        return {"node": self.node, "outcome": self.outcome, "why": self.why}


def end_engine_on_node(engines: NodeEngines, node: str, issue: str, reason: str) -> NodeEnd:
    """Ask the node to end the issue's engine, and say whether the node confirmed it."""
    try:
        engines.end_engine(node, issue)
    except NodeUnreachableError as error:
        return NodeEnd(node, NOT_CONFIRMED, f"the attempt {reason}; the node did not answer: {error}")
    return NodeEnd(node, CONFIRMED, f"the attempt {reason}; the node ended its engine")


class SSHNodeEngines:
    """Ends an engine on a node over ssh, with the stop line the caller gives.

    ``stop_line`` turns an issue number into the shell line that ends its
    engine on the node; the engine's adapter owns that line, so it is handed in.
    """

    def __init__(
        self,
        stop_line: Callable[[str], str],
        *,
        run: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        """Bind the ender to the stop line and the process runner."""
        self._stop_line = stop_line
        self._run: Callable[..., Any] = run or subprocess.run

    def end_engine(self, node: str, issue: str) -> None:
        """Run the stop line on the node; a node ssh cannot reach raises ``NodeUnreachableError``."""
        ssh = shutil.which("ssh")
        if not ssh:
            msg = "ssh is not installed"
            raise NodeUnreachableError(msg)
        try:
            done = self._run(
                [ssh, node, self._stop_line(issue)],
                capture_output=True,
                text=True,
                timeout=END_TIMEOUT_S,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as error:
            raise NodeUnreachableError(str(error)) from None
        if done.returncode not in {0, _NOTHING_MATCHED}:
            tail = (done.stderr or done.stdout or "").strip().splitlines()[-1:]
            what = "cannot be reached" if done.returncode == _SSH_UNREACHED else "failed to end the engine"
            msg = f"{node} {what}: {'; '.join(tail)}"
            raise NodeUnreachableError(msg)


__all__ = [
    "CONFIRMED",
    "NOT_CONFIRMED",
    "NodeEnd",
    "NodeEngines",
    "NodeUnreachableError",
    "SSHNodeEngines",
    "end_engine_on_node",
]
