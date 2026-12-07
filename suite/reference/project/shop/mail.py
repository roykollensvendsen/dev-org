"""The order confirmation e-mail.

The delivery date is not in the confirmation yet: that is what issue #17
delivers, from the order's shipping estimate.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

#: One order a confirmation names: its id and its customer.
Order = dict[str, Any]

TEMPLATE = Path(__file__).parent / "templates" / "mail" / "confirmation.txt"


def confirmation_lines(order: Order) -> list[str]:
    """The lines of the confirmation for one order.

    The delivery date is not among them yet: issue #17 adds it, taken from
    the order's shipping estimate.
    """
    text = TEMPLATE.read_text(encoding="utf-8")
    return [
        line.replace("{order_id}", str(order["id"])).replace("{customer}", str(order["customer"]))
        for line in text.splitlines()
    ]
