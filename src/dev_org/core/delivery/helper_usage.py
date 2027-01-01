"""The tokens and money one engine session claims, its helper sessions counted in (issue #6500).

An engine may start helper sessions of its own, such as a sub-agent, and its
usage report then names them under ``helpers`` (DEL-R43). The claimed total of
a measure is the sum over the main session and every helper. When one of them
named nothing for a measure, the total is unknown (``None``): it is never
estimated, and a missing figure is never read as 0.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

__all__ = ["claimed_money", "claimed_part", "sessions_of"]


def sessions_of(usage: object) -> list[object]:
    """The main session's report and each helper session's report, main first."""
    if usage is None:
        return []
    helpers = getattr(usage, "helpers", ())
    return [usage, *helpers] if isinstance(helpers, tuple | list) else [usage]


def claimed_part(usage: object, name: str) -> int | None:
    """The sum of one whole-number part over the session and its helpers; None if one lacks it."""
    sessions = sessions_of(usage)
    if not sessions:
        return None
    total = 0
    for session in sessions:
        value = _whole_number(getattr(session, name, None))
        if value is None:
            return None
        total += value
    return total


def claimed_money(usage: object) -> dict[str, str] | None:
    """The money the session and its helpers claim, as ``{"amount", "currency"}``; None if unknown.

    Unknown when any session named no cost, or when the sessions named
    different currencies, since no rate between them is known.
    """
    currencies: set[str] = set()
    total = Decimal(0)
    sessions = sessions_of(usage)
    for session in sessions:
        cost = _cost(session)
        if cost is None:
            return None
        currencies.add(cost[0])
        total += cost[1]
    if len(currencies) != 1:  # no session at all, or currencies with no known rate between them
        return None
    return {"amount": str(total), "currency": currencies.pop()}


def _whole_number(value: object) -> int | None:
    """``value`` when it is a whole number, else None (a bool is no count)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _cost(session: object) -> tuple[str, Decimal] | None:
    """One session's claimed cost as ``(currency, amount)``, None when it named none."""
    amount, currency = getattr(session, "cost_amount", None), getattr(session, "cost_currency", None)
    if not isinstance(amount, str) or not isinstance(currency, str) or not currency:
        return None
    try:
        return currency, Decimal(amount)
    except InvalidOperation:
        return None
