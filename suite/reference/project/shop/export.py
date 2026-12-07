"""Order export.

The spreadsheet is not finished yet: issue #16 delivers it, with one row for
each order line and rows that add up to each order's total.
"""

from __future__ import annotations

from typing import Any

#: One order an export holds: its id and its total in cents.
Order = dict[str, Any]


def export_orders(orders: list[Order]) -> str:
    """The spreadsheet as text: a header row, then one line per order.

    Issue #16 changes this to one row for each order line, with the rows of
    one order adding up to that order's total.
    """
    lines = ["order_id,total_cents"]
    for order in orders:
        lines.append(f"{order['id']},{order['total_cents']}")
    return "\n".join(lines) + "\n"
