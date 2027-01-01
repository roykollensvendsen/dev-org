"""Chooses the machines adapters behind the core's machines door (issue #3502).

The core's door (``dev_org.model.machines.machines_door``) names what a command may ask
of a machine. This module is the composition that picks who answers: the
runtime for this machine's places and disks, the providers for a rented room,
and the ssh nodes for the loop's other machines (issue #3532). Those own every
answer; nothing is worked out here. The machine ``dev-org deploy`` sets up is
picked in ``dev_org.service.hosts.host_choice``.
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any

from dev_org.adapters.agents.ssh import NodeLanes
from dev_org.adapters.agents.ssh.node import ssh_nodes
from dev_org.adapters.machines.providers.jobs import new_key, resolve_commit, run_job
from dev_org.adapters.machines.providers.sandbox_io import SandboxIO
from dev_org.adapters.machines.providers.spend import SpendGuard
from dev_org.adapters.machines.runtime.capacity import InFlight, machine_places, with_draining
from dev_org.adapters.machines.runtime.disk_guard import disk_guard
from dev_org.foundation.state.trace_records import rented_rows

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence, Sized
    from pathlib import Path

    from dev_org.adapters.agents.ssh.node import SshNode
    from dev_org.core.run.machines.places_door import RentedMachines
    from dev_org.model.machines.machines_door import (
        BuildLanes,
        JobRequest,
        JobResult,
        LoopMachine,
        RentedRooms,
    )
    from dev_org.model.machines.places import Limits, Places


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


class _RentedMachines:
    """The core's ``RentedMachines``, answered by the rented-place adapter."""

    @property
    def name(self) -> str:
        return rented_rows.NAME

    def open_machines(
        self, events: Iterable[Mapping[str, object]], place: str
    ) -> dict[str, dict[str, object]]:
        return rented_rows.open_machines(events, place)


def rented_machines() -> RentedMachines:
    """The rented machines the places command reads, behind the core's door (issue #4274)."""
    return _RentedMachines()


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
