"""The machines one rented place has now, and the deliveries on each (issue #2575).

Lanes are asked for per place. The pool rents a machine when no rented one
has room, measures it with the same rule as the hub's own machine, and gives
it back once it has stood idle. Renting is slow, so it happens beside the
loop: :meth:`RentedPool.has_room` answers at once, and a lane that must wait
for a machine opens on a later look. A refused machine therefore never fails
a delivery, and nothing runs on the hub instead (ADR-DEV-024).
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Protocol

from dev_org.providers.sandbox_io import SandboxSpec
from dev_org.providers.spend import SpendRefused
from dev_org.runtime.capacity import MEASURE_ARGV, count_places, parse_machine

if TYPE_CHECKING:
    from collections.abc import Callable
    from decimal import Decimal

    from dev_org.providers.sandbox_io import SandboxIO
    from dev_org.providers.spend import Reservation
    from dev_org.runtime.capacity import Minimums

#: A machine that has run no delivery for this long is given back.
IDLE_S = 10 * 60
#: How long a place stays closed after a refused or failed rent.
CLOSED_S = 10 * 60
#: How long to wait before asking again to end a machine that did not end.
RETURN_RETRY_S = 60
#: How long measuring a machine, or waiting for a rent under way, may take.
MEASURE_S = 60
CLOSE_WAIT_S = 10 * 60


class Money(Protocol):
    """The spending guard as the pool needs it: hold the worst case, then settle."""

    def reserve(self, key: str) -> Reservation:
        """Hold one machine's whole lifetime against the cap, or raise ``SpendRefused``."""
        ...

    def settle(self, reservation: Reservation, cost_usd: Decimal | None) -> None:
        """Record what the machine cost; ``None`` is unknown, never zero."""
        ...


@dataclass(frozen=True)
class Offer:
    """What one machine at a place is, and the room and time a delivery needs on it."""

    place: str
    image: str
    size: str
    lifetime_s: int
    delivery_s: int
    minimums: Minimums
    #: The only hosts a machine may reach; none means no network at all.
    egress: tuple[str, ...] = ()


@dataclass
class RentedMachine:
    """One rented machine: what it holds, what runs there, and since when it is idle."""

    name: str
    reservation: Reservation
    holds: int
    rented_at: float
    idle_since: float
    issues: set[str] = field(default_factory=set)
    returning: bool = False
    return_after: float = 0.0


def _in_thread(step: Callable[[], None]) -> None:
    threading.Thread(target=step, name="dev-org-rented-place", daemon=True).start()


class RentedPool:
    """Rent, fill and give back the machines of one place."""

    def __init__(  # noqa: PLR0913 - the place's own ports and the test's clock, keyword-only
        self,
        *,
        offer: Offer,
        sandbox: SandboxIO,
        money: Money,
        on_event: Callable[[str, dict[str, object]], None],
        clock: Callable[[], float] = time.monotonic,
        beside: Callable[[Callable[[], None]], None] = _in_thread,
    ) -> None:
        """Start with no machine; ``beside`` runs a slow step without holding the loop."""
        self.offer, self.sandbox, self.money = offer, sandbox, money
        self.on_event, self._clock, self._beside = on_event, clock, beside
        self.machines: list[RentedMachine] = []
        self._changed = threading.Condition()
        self._renting = self._closing = False
        self._closed_until: float | None = None

    # -- what the loop asks -------------------------------------------------
    def has_room(self) -> bool:
        """Whether a delivery may start here now; asks for a machine when none has room."""
        with self._changed:
            if self._free() is not None:
                return True
            if not self._may_rent():
                return False
            self._renting = True
        self._beside(self._rent)
        with self._changed:
            return self._free() is not None

    def claim(self, issue: str) -> str | None:
        """Put ``issue`` on the first machine with room; the machine's name, or None."""
        with self._changed:
            machine = self._free()
            if machine is None:
                return None
            machine.issues.add(issue)
            return machine.name

    def release(self, issue: str) -> None:
        """Free the room ``issue`` used; its machine is idle from now when it was the last."""
        with self._changed:
            for machine in self.machines:
                if issue in machine.issues:
                    machine.issues.remove(issue)
                    machine.idle_since = self._clock()

    def tick(self) -> None:
        """Give back, beside the loop, every machine idle for ten minutes or past its time."""
        for machine in self._take(self._due):
            self._beside(partial(self._give_back, machine))

    def close(self) -> None:
        """Give back every machine, once a rent under way has ended; for the loop's end."""
        with self._changed:
            self._closing = True
            self._changed.wait_for(lambda: not self._renting, timeout=CLOSE_WAIT_S)
        for machine in self._take(lambda machine: not machine.issues):
            self._give_back(machine, why="the loop ended")

    def give_back_left(self, name: str, reservation: Reservation) -> None:
        """Give back a machine that a loop which is gone left running."""
        self._give_back(RentedMachine(name, reservation, 0, 0.0, 0.0), why="left by a loop that is gone")

    # -- decisions, all made under the lock ---------------------------------
    def _free(self) -> RentedMachine | None:
        return next((machine for machine in self.machines if self._takes_one_more(machine)), None)

    def _takes_one_more(self, machine: RentedMachine) -> bool:
        """Room for one more, with time left to finish it inside the reserved lifetime."""
        left = machine.rented_at + self.offer.lifetime_s - self._clock()
        room = len(machine.issues) < machine.holds
        return room and not machine.returning and left >= self.offer.delivery_s

    def _may_rent(self) -> bool:
        if self._renting or self._closing:
            return False
        return self._closed_until is None or self._clock() >= self._closed_until

    def _due(self, machine: RentedMachine) -> bool:
        now = self._clock()
        if machine.issues or now < machine.return_after:
            return False
        return now - machine.idle_since >= IDLE_S or not self._takes_one_more(machine)

    def _take(self, chosen: Callable[[RentedMachine], bool]) -> list[RentedMachine]:
        """The chosen machines, closed to new deliveries before anything slow happens."""
        with self._changed:
            found = [machine for machine in self.machines if not machine.returning and chosen(machine)]
            for machine in found:
                machine.returning = True
            return found

    # -- the slow steps, outside the lock -----------------------------------
    def _rent(self) -> None:
        """Rent and measure one machine, or close the place for a while and say why."""
        try:
            self._rent_one()
        except Exception as error:  # noqa: BLE001 - every reason closes the place and is traced
            self._refused(error)
        finally:
            with self._changed:
                self._renting = False
                self._changed.notify_all()

    def _rent_one(self) -> None:
        key = f"dev-org-{self.offer.place}-{uuid.uuid4().hex[:12]}"
        reservation = self.money.reserve(key)
        began = self._clock()
        try:
            name = self.sandbox.create(spec=self._spec(reservation), idempotency_key=key)
        except Exception:
            self._end_unnamed(key, reservation)
            raise
        machine = RentedMachine(name, reservation, 0, began, began)
        self._tell(
            "place.rented",
            machine,
            key=key,
            day=reservation.day,
            backend=reservation.backend,
            reserved_usd=str(reservation.reserved_usd),
        )
        try:
            machine.holds = self._measure(name)
        except Exception:
            self._keep(machine)
            raise
        self._keep(machine)

    def _keep(self, machine: RentedMachine) -> None:
        """List the machine; one that holds nothing is due back at the next tick."""
        machine.idle_since = self._clock()
        with self._changed:
            self.machines.append(machine)

    def _measure(self, name: str) -> int:
        """How many deliveries the machine holds, by the rule the hub uses for itself."""
        ran = self.sandbox.exec(resource_id=name, argv=MEASURE_ARGV, timeout_s=MEASURE_S)
        if ran.exit_code != 0:
            msg = f"{name} could not be measured: exit code {ran.exit_code}"
            raise RuntimeError(msg)
        places = count_places(parse_machine(ran.output_tail), self.offer.minimums)
        if places.count < 1:
            msg = f"{name} holds no delivery: short of {places.short} ({places.free} free)"
            raise RuntimeError(msg)
        return places.count

    def _end_unnamed(self, key: str, reservation: Reservation) -> None:
        """End what a failed create may still have made; the whole reservation keeps counting."""
        try:
            for name in self.sandbox.live(prefix=key):
                self.sandbox.end(name)
        finally:
            self.money.settle(reservation, None)

    def _give_back(self, machine: RentedMachine, *, why: str = "") -> None:
        reason = why or f"no delivery for {int(self._clock() - machine.idle_since)} s"
        try:
            cost = self.sandbox.end(machine.name)
        except Exception as error:  # noqa: BLE001 - it is still billed, so it is asked again
            self._tell("place.return_failed", machine, why=str(error))
            with self._changed:
                machine.returning, machine.return_after = False, self._clock() + RETURN_RETRY_S
            return
        with self._changed:
            self.machines = [other for other in self.machines if other is not machine]
        self._tell("place.returned", machine, why=reason, cost_usd=None if cost is None else str(cost))
        try:
            self.money.settle(machine.reservation, cost)
        except Exception as error:  # noqa: BLE001 - unsettled, the whole reservation keeps counting
            self._tell("place.settle_failed", machine, why=str(error))

    def _refused(self, error: Exception) -> None:
        with self._changed:
            self._closed_until = self._clock() + CLOSED_S
        why = error.reason if isinstance(error, SpendRefused) else f"{type(error).__name__}: {error}"
        self.on_event("place.refused", {"place": self.offer.place, "why": why, "closed_s": CLOSED_S})

    def _tell(self, kind: str, machine: RentedMachine, **more: object) -> None:
        self.on_event(kind, {"place": self.offer.place, "machine": machine.name, **more})

    def _spec(self, reservation: Reservation) -> SandboxSpec:
        return SandboxSpec(
            image=self.offer.image,
            size=self.offer.size,
            network="allowlist" if self.offer.egress else "deny_all",
            egress_allowlist=self.offer.egress,
            lifetime_s=self.offer.lifetime_s,
            cap_usd=reservation.reserved_usd,
            labels=(("dev-org-place", self.offer.place),),
        )


__all__ = ["CLOSED_S", "IDLE_S", "Money", "Offer", "RentedMachine", "RentedPool"]
