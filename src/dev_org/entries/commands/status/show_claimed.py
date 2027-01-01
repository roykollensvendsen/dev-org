"""What the engine claimed one attempt used, read from its own records (DEL-R43).

Each engine session of an attempt, helper sessions included, writes one
``session.usage`` record. This module adds those records up into the
attempt's engine time, tokens and money, and writes them as the ``used`` row
and as fields of ``dev-org.issue.v1``. Every figure is the engine's claim,
so the text marks each one ``(claimed)``. A part no record reported reads
``unknown`` and is ``null`` in JSON; nothing is estimated, and the prices
from the settings are never used for the money. The ``used`` row also counts
the model calls that failed and were retried, when there were any (DEL-R55).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

from dev_org.core.board.issues import show_door
from dev_org.entries.cli import cli_view

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from dev_org.foundation.state.models import Event


@dataclass(frozen=True)
class Claimed:
    """The sums of one attempt's usage records; None for a part none reported.

    ``partial`` names the parts only some of the records reported, so their
    sum is a floor and reads ``at least``.
    """

    engine_s: int | None
    tokens: int | None
    money: dict[str, Decimal] | None
    partial: frozenset[str] = frozenset()
    retries: int | None = None


def _whole(value: object) -> int | None:
    """One whole number from a record, None when it holds none."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _engine_s(payload: Mapping[str, object]) -> int | None:
    """The seconds one session ran: its own ``engine_s``, else its ``latency_ms``."""
    seconds = _whole(payload.get("engine_s"))
    if seconds is not None:
        return seconds
    millis = _whole(payload.get("latency_ms"))
    return None if millis is None else round(millis / 1000)


def _tokens(payload: Mapping[str, object]) -> int | None:
    """Every token one session reported, in and out; None unless it named both."""
    tokens_in, tokens_out = _whole(payload.get("tokens_in")), _whole(payload.get("tokens_out"))
    if tokens_in is None or tokens_out is None:
        return None
    return tokens_in + tokens_out


def _money(payload: Mapping[str, object]) -> tuple[str, Decimal] | None:
    """The money the engine itself reported for one session, never a settings price."""
    money = payload.get("money")
    if not isinstance(money, dict):
        return None
    amount, currency = money.get("amount"), money.get("currency")
    if not isinstance(amount, str) or not isinstance(currency, str) or not currency:
        return None
    try:
        return currency, Decimal(amount)
    except InvalidOperation:
        return None


def _sum_ints(values: list[int | None]) -> tuple[int | None, bool]:
    """The sum of the known values, and whether some value was unknown."""
    known = [value for value in values if value is not None]
    return (sum(known) if known else None), len(known) < len(values)


def _sum_money(values: list[tuple[str, Decimal] | None]) -> tuple[dict[str, Decimal] | None, bool]:
    """Each currency summed on its own, and whether some session's money was unknown."""
    totals: dict[str, Decimal] = {}
    for value in values:
        if value is not None:
            totals[value[0]] = totals.get(value[0], Decimal(0)) + value[1]
    return (totals or None), any(value is None for value in values)


def claimed_of(events: Iterable[Event]) -> Claimed | None:
    """The attempt's claimed use over all its sessions, or None when none reported.

    ``events`` are the attempt's events; only its ``session.usage`` records count.
    """
    payloads = _usage_payloads(events)
    if not payloads:
        return None
    return _summed(
        _sum_ints(list(map(_engine_s, payloads))),
        _sum_ints(list(map(_tokens, payloads))),
        _sum_money(list(map(_money, payloads))),
        _sum_ints([_whole(payload.get("retries")) for payload in payloads]),
    )


def claimed_of_reports(reports: Iterable[Mapping[str, object]]) -> Claimed | None:
    """The claimed use the attempt's end reports name, or None when it has none.

    An end report is the ``used`` member of a ``delivery.finished`` or
    ``session.ended`` record, with ``engine_s``, ``tokens`` and ``money``.
    It is read only when the attempt wrote no ``session.usage`` record.
    """
    listed = list(reports)
    if not listed:
        return None
    return _summed(
        _sum_ints([_whole(report.get("engine_s")) for report in listed]),
        _sum_ints([_whole(report.get("tokens")) for report in listed]),
        _sum_money(list(map(_money, listed))),
    )


def _summed(
    engine: tuple[int | None, bool],
    tokens: tuple[int | None, bool],
    money: tuple[dict[str, Decimal] | None, bool],
    retries: tuple[int | None, bool] = (None, False),
) -> Claimed:
    """One :class:`Claimed` from its sums, each with whether some value was unknown."""
    sums = {"engine_s": engine, "tokens": tokens, "money": money, "retries": retries}
    partial = frozenset(name for name, (total, gap) in sums.items() if gap and total is not None)
    return Claimed(engine[0], tokens[0], money[0], partial, retries[0])


def _usage_payloads(events: Iterable[Event]) -> list[dict[str, object]]:
    """The payloads of the ``session.usage`` records among ``events``."""
    return [
        event.payload
        for event in events
        if event.event_type == "session.usage" and isinstance(event.payload, dict)
    ]


def _part(word: str | None, name: str, claimed: Claimed, unknown: str) -> str:
    """One part of the ``used`` row: the claimed figure, or its ``unknown`` words."""
    if word is None:
        return unknown
    floor = "at least " if name in claimed.partial else ""
    return cli_view.claimed(f"{floor}{word}")


def tokens_and_money_text(claimed: Claimed) -> str:
    """The tokens and the money of ``claimed``, each marked ``(claimed)`` or ``unknown``."""
    tokens = None if claimed.tokens is None else show_door.format_tokens(claimed.tokens)
    money = None if claimed.money is None else show_door.format_money(claimed.money)
    parts = [
        _part(tokens, "tokens", claimed, "tokens unknown"),
        _part(money, "money", claimed, "money unknown"),
    ]
    return ", ".join(parts)


def _retried(claimed: Claimed) -> list[str]:
    """The words for the retried model calls, in the pull request's own form; none for 0 or unknown."""
    if claimed.retries is None:
        return []
    return show_door.retried_words((claimed.retries, "retries" not in claimed.partial))


def used_text(claimed: Claimed) -> str:
    """The ``used`` row: engine time, tokens, money and any retried calls, each marked ``(claimed)``."""
    engine = None if claimed.engine_s is None else show_door.format_duration(claimed.engine_s)
    time = _part(engine, "engine_s", claimed, "engine time unknown")
    return ", ".join([time, tokens_and_money_text(claimed), *_retried(claimed)])


def money_field(claimed: Claimed) -> list[dict[str, str]] | None:
    """The money as one ``{"currency", "amount"}`` per currency, ``None`` when unknown."""
    if claimed.money is None:
        return None
    return [{"currency": key, "amount": str(claimed.money[key])} for key in sorted(claimed.money)]


def json_fields(claimed: Claimed | None) -> dict[str, object]:
    """The three claimed figures as fields of ``dev-org.issue.v1``, ``null`` when unknown.

    ``used_money`` lists one ``{"currency", "amount"}`` per currency, the
    amount as the exact decimal string, since two currencies are never added.
    """
    if claimed is None:
        return {"used_engine_s": None, "used_tokens": None, "used_money": None}
    return {
        "used_engine_s": claimed.engine_s,
        "used_tokens": claimed.tokens,
        "used_money": money_field(claimed),
    }


__all__ = [
    "Claimed",
    "claimed_of",
    "claimed_of_reports",
    "json_fields",
    "money_field",
    "tokens_and_money_text",
    "used_text",
]
