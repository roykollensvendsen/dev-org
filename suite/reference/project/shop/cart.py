"""The cart: its items, their prices, and the total.

Shipping is not in the total yet: that is what issue #11 delivers. The empty
cart says nothing yet either: that is what issue #12 delivers.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CartItem:
    """One line of the cart: a product, its unit price, and how many."""

    name: str
    unit_price_cents: int
    quantity: int

    @property
    def line_total_cents(self) -> int:
        """The price of this line: the unit price times the quantity."""
        return self.unit_price_cents * self.quantity


class Cart:
    """The shopping cart of one customer."""

    def __init__(self) -> None:
        self._items: list[CartItem] = []

    @property
    def items(self) -> tuple[CartItem, ...]:
        """The lines of the cart, in the order they were added."""
        return tuple(self._items)

    @property
    def is_empty(self) -> bool:
        """True when the cart holds no item."""
        return not self._items

    def add(self, name: str, unit_price_cents: int, quantity: int = 1) -> None:
        """Add one product line to the cart."""
        if quantity < 1:
            msg = f"quantity must be at least 1, got {quantity}"
            raise ValueError(msg)
        self._items.append(CartItem(name, unit_price_cents, quantity))

    def remove(self, name: str) -> None:
        """Remove every line of one product from the cart."""
        self._items = [item for item in self._items if item.name != name]

    @property
    def total_cents(self) -> int:
        """The total of the items.

        Shipping is not in it yet: issue #11 adds it, and a cart at the
        free-shipping limit ships free.
        """
        return sum(item.line_total_cents for item in self._items)
