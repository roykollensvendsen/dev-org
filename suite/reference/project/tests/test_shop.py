"""The shop's own checks: they pass at the start of the story.

These are the tests the project holds before any issue is delivered. The
tests each issue names arrive with that issue's delivery, and `make check`
runs them all.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shop import cart, export, mail, money, payment  # noqa: E402


def test_cart_total_adds_the_items():
    """The total is the sum of the lines."""
    shop_cart = cart.Cart()
    shop_cart.add("mug", 1250, 2)
    shop_cart.add("tea", 350, 1)
    assert shop_cart.total_cents == 2850


def test_empty_cart_is_empty():
    """A new cart holds nothing."""
    assert cart.Cart().is_empty


def test_price_shows_the_amount():
    """A price shows as money, without two decimals yet (issue #13)."""
    assert money.format_price(1250) == "12.5"


def test_export_has_one_line_per_order():
    """The export holds one line per order, not per line of an order."""
    text = export.export_orders([{"id": "o-1", "total_cents": 1600}])
    assert text.splitlines() == ["order_id,total_cents", "o-1,1600"]


def test_confirmation_names_the_order():
    """The confirmation names the order and its customer."""
    lines = mail.confirmation_lines({"id": "o-1", "customer": "the customer"})
    assert any("o-1" in line for line in lines)


def test_card_payment_is_taken():
    """Card is taken; the invoice provider is not chosen (issue #15)."""
    assert payment.take_payment("card") == "card taken"
