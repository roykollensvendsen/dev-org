"""What sessions cost and how money reads, from ``session.usage`` payloads (LOG-R23, LOG-R34).

This is the one cost calculation: ``dev-org show`` sums one issue with it, and
``dev-org flow`` the merged issues and the phases of a period. The cost of a
record is its tokens times the prices the record itself carries, so a later
change of price never changes an old cost. It only adds and formats amounts,
so it imports nothing from the journal's store (issue #5716).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, TypeGuard

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: The prices of a record are per this many tokens.
_TOKENS_PER_PRICE = Decimal(1_000_000)


@dataclass(frozen=True)
class CostSum:
    """The known money of some records, one sum per currency, and how many had no known cost."""

    totals: dict[str, Decimal]
    unknown: int


def _is_int(value: object) -> TypeGuard[int]:
    """Whether a value is a whole number (a boolean is not one)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _price(value: object) -> Decimal | None:
    """One price as a Decimal, ``None`` when the record did not carry one."""
    if isinstance(value, str):
        try:
            return Decimal(value)
        except ArithmeticError:
            return None
    return Decimal(value) if _is_int(value) else None


def record_cost(payload: Mapping[str, object]) -> tuple[str, Decimal] | None:
    """The currency and money one usage record cost, or None when the cost is unknown.

    A record with no tokens or no price has an unknown cost, never 0.
    """
    tokens_in, tokens_out = payload.get("tokens_in"), payload.get("tokens_out")
    price_in = _price(payload.get("price_per_million_in"))
    price_out = _price(payload.get("price_per_million_out"))
    if not _is_int(tokens_in) or not _is_int(tokens_out) or price_in is None or price_out is None:
        return None
    currency = payload.get("price_currency")
    if not isinstance(currency, str) or not currency:
        currency = "USD"
    return currency, (tokens_in * price_in + tokens_out * price_out) / _TOKENS_PER_PRICE


def sum_costs(payloads: Iterable[Mapping[str, object]]) -> CostSum:
    """The records' costs added up; two currencies are never added to each other."""
    totals: dict[str, Decimal] = {}
    unknown = 0
    for payload in payloads:
        cost = record_cost(payload)
        if cost is None:
            unknown += 1
            continue
        currency, amount = cost
        totals[currency] = totals.get(currency, Decimal(0)) + amount
    return CostSum(totals=totals, unknown=unknown)


def format_money(totals: Mapping[str, Decimal]) -> str:
    """The money a sum holds, one part per currency (LOG-R23).

    Amounts in two currencies are never added: each currency is summed on
    its own and the parts read ``USD 0.12 and EUR 0.05``. Each amount is
    rounded half up to two decimals, once.
    """
    parts = []
    for currency in sorted(totals):
        amount = totals[currency].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        parts.append(f"{currency} {amount:.2f}")
    return " and ".join(parts)


__all__ = ["CostSum", "format_money", "record_cost", "sum_costs"]
