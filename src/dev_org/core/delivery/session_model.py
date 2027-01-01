"""Reading an engine session's usage report, and the model it names (issue #1445).

An engine such as Claude Code picks its own model, so dev-org's configuration
may name none and the delivery recorded "unknown" in its trace, its commit
trailers and its pull request. The session's usage report may name the model
it really ran on; the delivery then records that one.
"""

from __future__ import annotations

from contextlib import suppress
from decimal import Decimal, InvalidOperation


def read_session_usage(engine: object) -> object | None:
    """What ``engine``'s last session reported it used, or None; a failing read never fails a delivery."""
    report_usage = getattr(engine, "session_usage", None)
    if not callable(report_usage):
        return None
    with suppress(Exception):
        usage: object | None = report_usage()
        return usage
    return None


def session_model(usage: object | None, configured: str) -> str:
    """The model the session named in ``usage``, else the ``configured`` one."""
    named = getattr(usage, "model", None)
    return named.strip() if isinstance(named, str) and named.strip() else configured


# The tokens and money one session claims, its helper sessions (a sub-agent) counted
# in (issue #6500, DEL-R43). One silent session makes a measure unknown, never 0.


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
    for session in sessions_of(usage):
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
