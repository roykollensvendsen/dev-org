"""Money: prices in cents, and the way they are shown.

A shown price does not keep two decimals yet: that is what issue #13
delivers, everywhere in the shop.
"""

from __future__ import annotations


def format_price(cents: int) -> str:
    """Show a price as money.

    From issue #13 on, every price shows exactly two decimals; before it, a
    price of 1250 cents shows as ``12.5``.
    """
    return str(cents / 100)


def to_cents(amount: float) -> int:
    """The whole number of cents of an amount in money."""
    return round(amount * 100)
