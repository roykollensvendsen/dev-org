"""Open a rented place from its settings: its machines, its money and its job (issue #2575).

``[lanes.trajrl]`` asks for lanes; ``[places.trajrl]`` says what a machine
there costs and what it runs::

    [places.trajrl]
    program = "/opt/dev-org/trajrl"      # dev-org's own pinned copy
    launch_policies = ["..."]            # measured by a person (ADR-DEV-024)
    usd_per_hour = 0.5
    usd_per_day = 10.0
    egress = ["proxy.example"]           # the only hosts a machine may reach
    command = ["devorg-engine"]          # reads mandate.md and in.bundle, writes out.bundle

A paid run still needs ``DEVORG_PAID_RUNS=on`` and the durable journal; the
place's daily cap never lifts the hub's own.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import service
from dev_org.agents import registry
from dev_org.agents.leased_room import LeasedRoom
from dev_org.agents.sandbox_engine import SandboxEngine, SandboxTimes
from dev_org.agents.trajrl_adapter import TrajrlAdapter, TrajrlRun
from dev_org.commands import sandbox as sandbox_command
from dev_org.providers.sandbox_io import SandboxSpec
from dev_org.providers.spend import CAP_SETTING, GO_SWITCH, SpendGuard
from dev_org.providers.trajrl import PinnedProgram
from dev_org.runtime.capacity import Minimums
from dev_org.runtime.rented_pool import Offer

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from dev_org.core.limits import Limits
    from dev_org.providers.sandbox_io import SandboxIO
    from dev_org.providers.spend import Reservation

#: The delivery lease a sandbox run must fit under, and its fixed parts, in seconds.
TIMES = SandboxTimes(lease_s=3600, engine_s=1500, checks_s=1800, git_s=120)
#: What a delivery needs left of its machine's lifetime: the engine and the copying.
DELIVERY_S = TIMES.engine_s + TIMES.git_s
#: How long a machine is reserved for when the settings do not say.
DEFAULT_LIFETIME_HOURS = 4
_HOUR_S = 3600


class PlaceSettingsError(ValueError):
    """A rented place cannot be opened; the message says which setting is wrong."""


def _dollars(table: Mapping[str, object], name: str) -> Decimal | None:
    """A positive dollar amount, None when absent; anything else is refused."""
    value = table.get(name)
    if value is None:
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        amount = Decimal(0)
    if not amount.is_finite() or amount <= 0:
        msg = f"{name} must be a positive dollar amount, not {value!r}"
        raise PlaceSettingsError(msg)
    return amount


def _words(table: Mapping[str, object], name: str) -> tuple[str, ...]:
    value = table.get(name, [])
    if not isinstance(value, list):
        msg = f"{name} must be a list of words, not {value!r}"
        raise PlaceSettingsError(msg)
    return tuple(str(word) for word in value)


def open_trajrl(table: Mapping[str, object]) -> SandboxIO:
    """The TrajRL adapter on dev-org's pinned copy; it admits the copy before every create."""
    program = table.get("program")
    if not program:
        msg = "program must name dev-org's pinned copy of trajrl"
        raise PlaceSettingsError(msg)
    pinned = PinnedProgram(path=Path(str(program)), launch_policies=_words(table, "launch_policies"))
    return TrajrlAdapter(TrajrlRun(program=pinned))


#: Place name -> how its provider is opened. A name not here is refused, never run on the hub.
OPENERS: dict[str, Callable[[Mapping[str, object]], SandboxIO]] = {"trajrl": open_trajrl}


@dataclass(frozen=True)
class PlaceMoney:
    """The spending guard for one place, on a journal of its own per call."""

    place: str
    rate_usd_per_hour: Decimal
    cap_usd: Decimal | None
    lifetime_s: int

    def reserve(self, key: str) -> Reservation:
        """Hold one machine's whole lifetime against today's cap, or raise ``SpendRefused``."""
        journal = service._durable_operation_journal()
        try:
            return SpendGuard(journal, environ=self.environ()).reserve(
                backend=self.place,
                key=key,
                rate_usd_per_hour=self.rate_usd_per_hour,
                lifetime_s=self.lifetime_s,
            )
        finally:
            sandbox_command._close(journal)

    def settle(self, reservation: Reservation, cost_usd: Decimal | None) -> None:
        """Record what a returned machine cost; ``None`` keeps the whole reservation counting."""
        journal = service._durable_operation_journal()
        try:
            SpendGuard(journal).settle(reservation, cost_usd)
        finally:
            sandbox_command._close(journal)

    def environ(self) -> dict[str, str]:
        """The hub's go switch, and the smaller of the hub's daily cap and the place's."""
        return {GO_SWITCH: os.environ.get(GO_SWITCH, ""), CAP_SETTING: self._smaller_cap()}

    def _smaller_cap(self) -> str:
        hub = os.environ.get(CAP_SETTING, "").strip()
        if self.cap_usd is None:
            return hub
        if not hub:
            return str(self.cap_usd)
        try:
            return str(min(Decimal(hub), self.cap_usd))
        except InvalidOperation:
            return hub  # the guard refuses an unreadable cap by name


@dataclass(frozen=True)
class RentedPlace:
    """One place ready to rent at: its provider, its machines' offer, its money, its command."""

    sandbox: SandboxIO
    offer: Offer
    money: PlaceMoney
    command: tuple[str, ...]


def open_place(name: str, table: Mapping[str, object], limits: Limits) -> RentedPlace:
    """The place ``name`` from its ``[places.<name>]`` table, or ``PlaceSettingsError``."""
    if name not in OPENERS:
        msg = f"no adapter for place {name!r} (adapters: {', '.join(sorted(OPENERS))})"
        raise PlaceSettingsError(msg)
    rate, command = _dollars(table, "usd_per_hour"), _words(table, "command")
    if rate is None or not command:
        msg = f"[places.{name}] must name usd_per_hour and command"
        raise PlaceSettingsError(msg)
    lifetime_s = _lifetime_s(table)
    return RentedPlace(
        sandbox=OPENERS[name](table),
        offer=Offer(
            place=name,
            image=str(table.get("image", "")),
            size=str(table.get("size", "small")),
            lifetime_s=lifetime_s,
            delivery_s=DELIVERY_S,
            minimums=Minimums(
                memory=limits.memory_per_delivery,
                # One disk holds both the working copy and the temporary files there.
                other_disk=limits.disk_per_delivery + limits.temp_per_delivery,
                cores=limits.cores_per_delivery,
            ),
            egress=_words(table, "egress"),
        ),
        money=PlaceMoney(name, rate, _dollars(table, "usd_per_day"), lifetime_s),
        command=command,
    )


def _lifetime_s(table: Mapping[str, object]) -> int:
    hours = table.get("lifetime_hours", DEFAULT_LIFETIME_HOURS)
    if not isinstance(hours, (int, float)) or not hours * _HOUR_S > DELIVERY_S:
        msg = f"lifetime_hours must leave time for a delivery of {DELIVERY_S} s, not {hours!r}"
        raise PlaceSettingsError(msg)
    return int(hours * _HOUR_S)


def runs_away_from_the_hub(engine: str) -> bool:
    """Whether ``engine`` may run on a rented machine: known, and not on the owner's login."""
    spec = registry.lookup(engine)
    return spec is not None and not spec.own_login


@dataclass(frozen=True)
class RentedRoom:
    """The machine one delivery got, handed to the attempt in place of a local engine."""

    place: RentedPlace
    machine: str
    engine_name: str
    on_event: Callable[[str, dict[str, object]], None]

    @property
    def node(self) -> str:
        """Where the delivery runs, as ``place›machine``."""
        return f"{self.place.offer.place}›{self.machine}"

    def engine(self) -> SandboxEngine:
        """The engine that works on the machine, bundle in and bundle out (ADR-DEV-024)."""
        offer = self.place.offer
        spec = SandboxSpec(
            image=offer.image,
            size=offer.size,
            network="allowlist" if offer.egress else "deny_all",
            egress_allowlist=offer.egress,
            lifetime_s=offer.lifetime_s,
            cap_usd=self.place.money.rate_usd_per_hour * offer.lifetime_s / _HOUR_S,
        )
        engine = SandboxEngine(
            sandbox=LeasedRoom(self.place.sandbox, self.machine),
            spec=spec,
            command=self.place.command,
            times=TIMES,
            trace=lambda row: self.on_event("sandbox.progress", dict(row)),
        )
        engine.engine_name = self.engine_name
        return engine


__all__ = [
    "OPENERS",
    "PlaceMoney",
    "PlaceSettingsError",
    "RentedPlace",
    "RentedRoom",
    "open_place",
    "runs_away_from_the_hub",
]
