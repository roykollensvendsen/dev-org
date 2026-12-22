"""A spending cap for rented machines that holds across processes.

Implements issue #345 (epic #198; specification 7.2, ADR-DEV-024).

A rented machine costs money for as long as it runs. A paid run is off by
default and needs three things before a machine is made: an explicit go
(``DEVORG_PAID_RUNS=on``), a daily cap in dollars
(``DEVORG_SPEND_CAP_USD_PER_DAY``), and the durable operations journal in
PostgreSQL. There is no built-in cap: without one the run is refused.

``SpendGuard.reserve`` is called before a create. It reserves the most the
machine can cost, its hourly rate times the lifetime after which the
provider ends it, as one row in the operations journal. The check against
the cap and the write of the row are one step in the database, so two
processes that reserve at the same moment cannot both slip under the cap:
the day's total is the sum of the day's rows, whoever wrote them.

``SpendGuard.settle`` is called once the machine has ended, with what it
cost or ``None`` when the provider cannot say. A known cost replaces the
reservation in the day's total. An unknown cost is recorded as unknown and
the whole reservation keeps counting: it is never read as zero (acceptance
case A66, the budget frame).

A day is a calendar day in UTC. A local run costs nothing and does not go
through the guard; a refused paid run must not fall back to a local one,
which is the caller's rule to keep (specification 7.2).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

from dev_org.state.operation_journal import PostgresOperationJournal

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: The switch that allows a paid run. Like ``DEVORG_REMOTE_DISPATCH``, only
#: the exact value ``on`` switches it on; anything else is off.
GO_SWITCH = "DEVORG_PAID_RUNS"

#: The most all paid runs together may reserve in one UTC day, in dollars.
CAP_SETTING = "DEVORG_SPEND_CAP_USD_PER_DAY"

#: The kind of journal row a reservation is.
SPEND_OPERATION = "spend"

_SECONDS_PER_HOUR = 3600


class SpendRefused(Exception):  # noqa: N818 - named for what it says
    """A paid run may not start; ``reason`` says why in plain words."""

    def __init__(self, reason: str) -> None:
        """Keep the reason as the message."""
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Reservation:
    """What one machine may cost, held against one day's cap.

    ``key`` is the idempotency key the machine is created under, so a
    retried create finds the same reservation instead of making a second.
    """

    key: str
    backend: str
    day: str
    reserved_usd: Decimal

    @property
    def operation_key(self) -> str:
        """The reservation's row in the operations journal."""
        return f"{SPEND_OPERATION}-{self.key}"


def _over_cap(backend: str, worst: Decimal, total: Decimal, cap: Decimal) -> SpendRefused:
    """The refusal of a run whose worst cost would pass the day's cap."""
    return SpendRefused(
        f"a run on {backend} may cost up to {worst} USD, and today's paid runs have "
        f"already reserved {total} USD of the {cap} USD cap in {CAP_SETTING}"
    )


class SpendGuard:
    """Reserve before a rented machine is made, settle after it has ended.

    ``journal`` must be the PostgreSQL operations journal; any other is
    refused at the first reservation, because a cap kept in one process's
    memory is not shared with the next. ``environ`` is where the go switch
    and the cap are read, at each reservation; it defaults to the process
    environment. ``now`` gives the time that decides the day.
    """

    def __init__(
        self,
        journal: object,
        *,
        environ: Mapping[str, str] | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Bind the guard to a journal and to where its settings are read."""
        self._journal = journal
        self._environ = os.environ if environ is None else environ
        self._now = now

    def reserve(
        self,
        *,
        backend: str,
        key: str,
        rate_usd_per_hour: Decimal | None,
        lifetime_s: int | None,
    ) -> Reservation:
        """Hold rate times lifetime against today's cap, or raise ``SpendRefused``.

        Reserving again under the same ``key`` returns the first reservation
        and charges nothing more, but only for the same backend, day and
        amount; a key reused for anything else is refused, so a retry can
        never carry a bigger or a later charge past the cap. An unknown rate
        or lifetime (``None``) is refused: there is no worst case to hold.
        """
        if rate_usd_per_hour is None or lifetime_s is None:
            msg = (
                f"a run on {backend} cannot be held against the cap while its "
                f"{'hourly rate' if rate_usd_per_hour is None else 'lifetime'} is unknown"
            )
            raise SpendRefused(msg)
        if rate_usd_per_hour <= 0 or lifetime_s <= 0:
            msg = (
                "a reservation needs a positive rate and lifetime, "
                f"not {rate_usd_per_hour} USD/h for {lifetime_s} s"
            )
            raise ValueError(msg)
        self._go(backend)
        cap = self._cap()
        journal = self.shared_journal(backend)
        reserved = rate_usd_per_hour * lifetime_s / _SECONDS_PER_HOUR
        reservation = Reservation(key=key, backend=backend, day=self._today(), reserved_usd=reserved)
        row: dict[str, object] = {
            "operation_key": reservation.operation_key,
            "actor": "spend-guard",
            "operation": SPEND_OPERATION,
            "payload": {},
            "status": "reserved",
            "external_ref": None,
            "backend": backend,
            "day": reservation.day,
            "reserved_usd": str(reserved),
            "cost_usd": None,
            "charge_usd": str(reserved),
        }
        stored, total = journal.reserve_within_cap(row, cap=cap)
        if stored is None:
            raise _over_cap(backend, reserved, total, cap)
        kept = Reservation(
            key=key,
            backend=str(stored["backend"]),
            day=str(stored["day"]),
            reserved_usd=Decimal(str(stored["reserved_usd"])),
        )
        if kept != reservation:
            msg = (
                f"key {key} already holds {kept.reserved_usd} USD on {kept.backend} for "
                f"{kept.day}; it cannot be reused for {reserved} USD on {backend} for "
                f"{reservation.day}, so a new create needs a new key"
            )
            raise SpendRefused(msg)
        return kept

    def room_left(self, *, backend: str, rate_usd_per_hour: Decimal, lifetime_s: int) -> Decimal:
        """What today's cap has left before this run, or ``SpendRefused`` as ``reserve`` would.

        It only reads, for a dry run: nothing is held, so another process may
        still take the money before a real ``reserve`` does.
        """
        self._go(backend)
        cap, today = self._cap(), self._today()
        rows = self.shared_journal(backend).recorded(SPEND_OPERATION)
        charges = [Decimal(str(row["charge_usd"])) for row in rows if row.get("day") == today]
        total = sum(charges, Decimal(0))
        worst = rate_usd_per_hour * lifetime_s / _SECONDS_PER_HOUR
        if total + worst > cap:
            raise _over_cap(backend, worst, total, cap)
        return cap - total

    def shared_journal(self, backend: str) -> PostgresOperationJournal:
        """The journal every process counts in, or refuse one kept in memory."""
        if not isinstance(self._journal, PostgresOperationJournal):
            msg = (
                f"a run on {backend} needs the PostgreSQL operations journal, so that every "
                "process counts against the same cap; this one keeps the journal in memory"
            )
            raise SpendRefused(msg)
        return self._journal

    def _go(self, backend: str) -> None:
        """Refuse unless paid runs are switched on."""
        if self._environ.get(GO_SWITCH, "") != "on":
            msg = f"a run on {backend} costs money and stays off until {GO_SWITCH}=on is set"
            raise SpendRefused(msg)

    def _today(self) -> str:
        """The calendar day in UTC that a reservation counts in."""
        return self._now().astimezone(UTC).date().isoformat()

    def settle(self, reservation: Reservation, cost_usd: Decimal | None) -> None:
        """Record what the machine cost once it has ended; ``None`` is unknown.

        A known cost replaces the reservation in the day's total. An unknown
        cost keeps the whole reservation counting and is stored as unknown,
        never as zero. Settling again overwrites the earlier answer.
        """
        if cost_usd is not None and cost_usd < 0:
            msg = f"a cost cannot be negative, not {cost_usd}"
            raise ValueError(msg)
        journal = self._journal
        if not isinstance(journal, PostgresOperationJournal):
            msg = "a reservation is settled in the PostgreSQL operations journal it was made in"
            raise SpendRefused(msg)
        known = cost_usd is not None
        journal.record(
            {
                "operation_key": reservation.operation_key,
                "actor": "spend-guard",
                "operation": SPEND_OPERATION,
                "payload": {},
                "status": "settled" if known else "unknown",
                "external_ref": None,
                "backend": reservation.backend,
                "day": reservation.day,
                "reserved_usd": str(reservation.reserved_usd),
                "cost_usd": str(cost_usd) if known else None,
                "charge_usd": str(cost_usd) if known else str(reservation.reserved_usd),
            }
        )

    def _cap(self) -> Decimal:
        """Today's cap in dollars from the environment, or refuse."""
        raw = self._environ.get(CAP_SETTING, "").strip()
        try:
            cap = Decimal(raw)
        except InvalidOperation:
            cap = Decimal(0)
        if not cap.is_finite() or cap <= 0:
            msg = f"a paid run needs a daily cap in dollars in {CAP_SETTING}; there is no default"
            raise SpendRefused(msg)
        return cap


__all__ = ["CAP_SETTING", "GO_SWITCH", "SPEND_OPERATION", "Reservation", "SpendGuard", "SpendRefused"]
