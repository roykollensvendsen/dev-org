"""One delivery's folder on a rented machine that other deliveries share (issue #2575).

The sandbox engine makes a room, works in it and ends it. On a rented place
the machine is already there and outlives the delivery, so ``LeasedRoom``
answers the same ``SandboxIO`` calls with a folder of the delivery's own:
making the room makes the folder, and ending it removes the folder only.
Giving the machine back belongs to the place's pool.
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from dev_org.agents.protocol import EngineError

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from dev_org.providers.contracts import CapabilityReport
    from dev_org.providers.sandbox_io import ExecResult, SandboxIO, SandboxSpec

#: Where the deliveries' folders sit on the machine.
ROOT = "/work"
_FOLDER_TIMEOUT_S = 60


class LeasedRoom:
    """A ``SandboxIO`` whose one room is a folder on ``machine``."""

    def __init__(self, sandbox: SandboxIO, machine: str) -> None:
        """Work on ``machine`` through the provider's own ``sandbox``."""
        self._sandbox, self._machine, self._folder = sandbox, machine, ROOT

    def create(self, *, spec: SandboxSpec, idempotency_key: str) -> str:
        """Make the delivery's folder; the machine itself is already rented."""
        del spec
        self._folder = f"{ROOT}/{idempotency_key}"
        made = self._folder_step("mkdir", "-p", self._folder)
        if made.exit_code != 0:
            msg = f"no folder for the delivery on {self._machine}: {made.output_tail[-300:]}"
            raise EngineError(msg)
        return self._machine

    def describe(self, resource_id: str) -> CapabilityReport:
        """What the machine can do."""
        return self._sandbox.describe(resource_id)

    def exec(
        self, *, resource_id: str, argv: Sequence[str], timeout_s: int, cwd: str = "", stdin: bytes = b""
    ) -> ExecResult:
        """Run one command in the delivery's folder."""
        return self._sandbox.exec(
            resource_id=resource_id, argv=argv, timeout_s=timeout_s, cwd=cwd or self._folder, stdin=stdin
        )

    def put(self, *, resource_id: str, local: Path, remote: str) -> None:
        """Copy a file into the delivery's folder."""
        self._sandbox.put(resource_id=resource_id, local=local, remote=f"{self._folder}/{remote}")

    def get(self, *, resource_id: str, remote: str, local: Path) -> str:
        """Copy a file out of the delivery's folder; its SHA-256."""
        return self._sandbox.get(resource_id=resource_id, remote=f"{self._folder}/{remote}", local=local)

    def set_network(self, *, resource_id: str, network: str, allow: Sequence[str]) -> None:
        """Refused: the network is the whole machine's, and other deliveries use it."""
        del resource_id, network, allow
        msg = "one delivery cannot change the network of a machine it shares"
        raise EngineError(msg)

    def end(self, resource_id: str) -> None:
        """Remove the delivery's folder; the machine goes on, and the pool settles its cost."""
        del resource_id
        with contextlib.suppress(Exception):  # a folder left behind goes with the machine
            self._folder_step("rm", "-rf", self._folder)

    def live(self, *, prefix: str) -> list[str]:
        """The provider's own list of running machines."""
        return self._sandbox.live(prefix=prefix)

    def _folder_step(self, *argv: str) -> ExecResult:
        return self._sandbox.exec(resource_id=self._machine, argv=argv, timeout_s=_FOLDER_TIMEOUT_S)


__all__ = ["ROOT", "LeasedRoom"]
