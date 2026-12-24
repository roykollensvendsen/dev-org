"""Chooses the machines adapters behind the core's machines door (issue #3502).

The core's door (``dev_org.core.machines_door``) names what a command may ask
of a machine. This module is the composition that picks who answers: the
runtime for this machine's places and disks, the providers for a rented room,
the ssh nodes for the loop's other machines (issue #3532), and the gateway for
another machine reached over SSH (issue #3573). Those own every answer; nothing
is worked out here.
"""

from __future__ import annotations

import importlib
from functools import partial
from typing import TYPE_CHECKING, Any

from dev_org.agents.ssh_lanes import NodeLanes
from dev_org.agents.ssh_node import ssh_nodes
from dev_org.providers.jobs import new_key, resolve_commit, run_job
from dev_org.providers.sandbox_io import SandboxIO
from dev_org.providers.spend import SpendGuard
from dev_org.runtime.capacity import InFlight, machine_places, with_draining
from dev_org.runtime.disk_guard import disk_guard

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence, Sized
    from pathlib import Path

    from dev_org.agents.ssh_node import SshNode
    from dev_org.core.machines_door import (
        BuildLanes,
        JobRequest,
        JobResult,
        LoopMachine,
        RemoteMachine,
        RentedRooms,
    )
    from dev_org.core.places import Limits, Places
    from dev_org.gateway.ssh_host import SshHost


class _ThisMachine:
    """The core's ``LoopMachine``, answered by the runtime."""

    def in_flight(self) -> InFlight:
        return InFlight()

    def places(
        self,
        work_folder: Path,
        limits: Limits | None = None,
        in_flight: Callable[[], int] = lambda: 0,
        draining: Callable[[], Sized] = tuple,
    ) -> Callable[[], Places]:
        return machine_places(work_folder, limits, with_draining(in_flight, draining))

    def disk_low(self, work_folder: Path) -> Callable[[], dict[str, object] | None]:
        return disk_guard(work_folder)


class _ProviderRooms:
    """The core's ``RentedRooms``, answered by the providers and their spend guard."""

    def resolve_commit(self, repo: Path, ref: str) -> str:
        return resolve_commit(repo, ref)

    def new_key(self, commit: str, nonce: str) -> str:
        return new_key(commit, nonce)

    def run_job(self, request: JobRequest, *, sandbox: object, journal: object) -> JobResult:
        if not isinstance(sandbox, SandboxIO):
            msg = f"{type(sandbox).__name__} is not a rented-room adapter"
            raise TypeError(msg)
        return run_job(request, sandbox=sandbox, guard=SpendGuard(journal))


def loop_machine() -> LoopMachine:
    """The machine this process runs on."""
    return _ThisMachine()


def rented_rooms() -> RentedRooms:
    """The rented rooms, with every paid run held against the daily cap."""
    return _ProviderRooms()


def other_machines(table: Mapping[str, Any]) -> Sequence[SshNode]:
    """The other machines the settings' tables name, in order: its ssh nodes."""
    return ssh_nodes(table)


def lanes_running(command: str) -> BuildLanes[SshNode, Any]:
    """What builds the lanes that run ``command`` on the other machines, over ssh."""
    return partial(NodeLanes, command=command)


def remote_machine(host: str) -> RemoteMachine:
    """The machine that ``ssh <host>`` reaches."""
    # Loaded on the first call, not with this module: every command loads this
    # module at start, and only ``dev-org deploy`` reaches another machine.
    adapter: type[SshHost] = importlib.import_module("dev_org.gateway.ssh_host").SshHost
    return adapter(host)
