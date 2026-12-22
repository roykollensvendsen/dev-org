"""A build's budget: what the owner writes in the epic, and when it is used up.

GEN-R17: a build has a budget the owner writes in its epic before the first
slice is ready, one bullet each for attempts, for calendar days and for the
money cap. OD-GEN-5 settled the defaults: 200 attempts, 14 days and a money
cap the owner names (USD 150 for generation 2). When one is used up, the
build starts nothing new, writes a report and a record with the verdict
``not built``, and needs the owner.

Cost is what the engine reported, never an estimate (GEN-R17, GEN-R27). While
no cost can be read, the record says the money cap cannot hold. This module
owns the budget's shape: parsing the epic's bullets, deciding when a resource
is used up, and producing the record's ``budget`` field. It knows no board and
no engine — the caller reads the epic body and reports what was used.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The bullet a budget line starts with, under the epic's ``## Done when`` (GEN-R17).
_BULLET = re.compile(r"^-\s*Budget:\s*(.+?)\s*$")

#: Money as ``<currency> <amount>``, e.g. ``USD 150.00`` (GEN-R17).
_MONEY = re.compile(r"^(?P<currency>[A-Z]{3})\s+(?P<amount>\d[\d.,]*)$")

#: The settled defaults of OD-GEN-5: attempts, days and the money cap the owner names.
DEFAULT_ATTEMPTS = 200
DEFAULT_DAYS = 14

#: The owner named the money cap at USD 150 for generation 2 (OD-GEN-5).
DEFAULT_MONEY_AMOUNT = "150.00"
DEFAULT_MONEY_CURRENCY = "USD"


class BudgetError(ValueError):
    """An epic body does not hold the budget lines of GEN-R17."""


@dataclass(frozen=True)
class Budget:
    """A build's budget: attempts, calendar days, and a money cap.

    ``currency`` and ``amount`` are the money cap: what the build may spend.
    ``amount`` is a :class:`decimal.Decimal`, never a float, so money is never
    estimated or rounded away (GEN-R27).
    """

    attempts: int
    days: int
    currency: str
    amount: Decimal

    def money_cap(self) -> Decimal:
        """The money cap as a plain number, for a comparison against cost."""
        return self.amount


def parse_budget(body: str, *, attempts: int = DEFAULT_ATTEMPTS, days: int = DEFAULT_DAYS) -> Budget:
    """The budget of an epic body, from its ``- Budget:`` bullets (GEN-R17).

    GEN-R17 fixes one bullet for each resource: ``- Budget: 200 attempts``,
    ``- Budget: 14 days`` and ``- Budget: USD 150.00``, under the epic's
    ``## Done when``. Missing bullets take the settled defaults of OD-GEN-5;
    a bullet that does not name one of the three is refused. The owner writes
    the money cap; where none is written, the settled default stands.
    """
    budget = Budget(
        attempts=attempts,
        days=days,
        currency=DEFAULT_MONEY_CURRENCY,
        amount=Decimal(DEFAULT_MONEY_AMOUNT),
    )
    for line in body.splitlines():
        budget = _with_line(budget, line)
    _refuse_impossible(budget)
    return budget


def _with_line(budget: Budget, line: str) -> Budget:
    """The budget after one line of the epic; a line that is no budget bullet changes nothing."""
    match = _BULLET.match(line)
    if not match:
        return budget
    value = match.group(1)
    if value.endswith("attempts"):
        return replace(budget, attempts=_whole(value, "attempts"))
    if value.endswith("days"):
        return replace(budget, days=_whole(value, "days"))
    money = _MONEY.match(value)
    if not money:
        message = f"a budget line names no resource: {line!r}"
        raise BudgetError(message)
    return replace(budget, currency=money.group("currency"), amount=_amount(money.group("amount")))


def _refuse_impossible(budget: Budget) -> None:
    """Refuse a budget no build could run on: no attempt, no day, or less than no money."""
    if budget.attempts < 1 or budget.days < 1:
        message = (
            f"a budget must allow an attempt and a day, got {budget.attempts} attempts, {budget.days} days"
        )
        raise BudgetError(message)
    if budget.amount < 0:
        message = "a money cap cannot be negative"
        raise BudgetError(message)


def _whole(value: str, unit: str) -> int:
    """The leading whole number of a budget bullet, refusing a non-number."""
    head = value[: -len(unit)].strip()
    try:
        number = int(head)
    except ValueError:
        message = f"the {unit} budget is not a whole number: {value!r}"
        raise BudgetError(message) from None
    return number


def _amount(raw: str) -> Decimal:
    """One money amount as a Decimal, refusing anything that is not a number."""
    try:
        return Decimal(raw.replace(",", ""))
    except InvalidOperation:
        message = f"the money amount is not a number: {raw!r}"
        raise BudgetError(message) from None


#: The words the record's ``Kept apart`` and the build state use for a resource.
RESOURCE_ATTEMPTS = "attempts"
RESOURCE_DAYS = "days"
RESOURCE_MONEY = "money"


def used_up(
    budget: Budget,
    *,
    attempts_used: int,
    days_used: int,
    cost: Mapping[str, object] | None,
) -> str | None:
    """Which resource is used up, or ``None`` while none is (GEN-R17).

    The build starts nothing new when one resource is used up: the attempts
    or the calendar days reached their bullets, or the money cost reached the
    cap. ``cost`` is what the engine reported, never an estimate; ``None``
    (the engine reported no cost) means the money cap cannot be decided
    (GEN-R17), so it never reports the money cap as used up either — only an
    engine-reported cost can.
    """
    if attempts_used >= budget.attempts:
        return RESOURCE_ATTEMPTS
    if days_used >= budget.days:
        return RESOURCE_DAYS
    money = engine_cost(cost)
    if money is not None and money >= budget.money_cap():
        return RESOURCE_MONEY
    return None


def engine_cost(cost: Mapping[str, object] | None) -> Decimal | None:
    """The engine-reported cost as a Decimal, or ``None`` when none can be read.

    Cost is what the engine reported, never an estimate (GEN-R17, GEN-R27).
    The engine's ``used`` field carries money as ``{"amount": "0.12",
    "currency": "USD"}``; any other shape — a missing report, no money, or an
    amount that is not a number — is "no cost that can be read". The caller
    then says the money cap cannot hold, and ``used_up`` never reports the
    money cap as spent on an unread estimate.
    """
    if cost is None:
        return None
    amount = cost.get("amount")
    if not isinstance(amount, str):
        return None
    try:
        return _amount(amount)
    except BudgetError:
        return None


def money_cap_holds(budget: Budget, cost: Mapping[str, object] | None) -> bool:
    """Whether the money cap holds: the engine reported a cost under the cap.

    GEN-R17: cost is what the engine reported, never an estimate. While no
    cost can be read, the cap cannot hold — the record then says so
    (``money cap set, not enforced: cost unknown``). ``cost`` is the engine's
    own report; a ``None`` or a report with no readable money is "no cost at
    all", so the cap does not hold.
    """
    money = engine_cost(cost)
    if money is None or money < 0:
        return False
    return money < budget.money_cap()


def record_budget(budget: Budget, *, money_cap_held: bool) -> dict[str, object]:
    """The record's ``budget`` field as the printer reads it (GEN-E5, GEN-E15).

    The field holds the attempts and days the owner wrote, and whether the
    money cap held. The printer's ``Budget`` body line reads ``attempts`` and
    ``days`` from it, and ``money_cap_held`` decides between
    ``money cap enforced`` and ``money cap set, not enforced: cost unknown``.
    """
    return {
        "attempts": budget.attempts,
        "days": budget.days,
        "money_cap_held": money_cap_held,
    }
