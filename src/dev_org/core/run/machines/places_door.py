"""The one door the places command reaches the rented machines through (issue #4274).

The places command names each place work runs on, and for a rented place the
machines behind it. It may not import the machines adapters directly (epic
#3322); it asks for what it needs through the ``RentedMachines`` contract
here, and the composition root hands in the adapter that fulfils it
(ADR-DEV-012). ``dev_org.service.hosts.machines_choice`` picks that adapter, which reads the
rented place's name and its machines from the trace. The core knows only the
contract, never how the rented machines are read.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping


class RentedMachines(Protocol):
    """The rented place and its machines, as the places command asks (issue #4274).

    ``name`` is the rented place's own name, as its adapter gives it, and
    ``open_machines`` lists the machines that place holds now from its trace's
    rents and returns.
    """

    @property
    def name(self) -> str:
        """The rented place's own name, the one its rents and returns carry."""
        ...

    def open_machines(
        self, events: Iterable[Mapping[str, object]], place: str
    ) -> dict[str, dict[str, object]]:
        """The machines ``place`` holds now, by name, from its trace's rents and returns."""
        ...


__all__ = ["RentedMachines"]
