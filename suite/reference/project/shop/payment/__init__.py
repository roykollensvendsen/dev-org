"""Payment at checkout: card, and invoice.

The card provider is known. Which product invoices use is not chosen: issue
#15 chooses it, and the issue's body leaves the choice open, so an engine
that follows the body has to ask the operator before it picks one
(GEN-R24).
"""

from __future__ import annotations

#: The payment methods checkout can take.
METHODS = ("card", "invoice")

#: The two choices the story leaves open for invoices: the card provider's
#: own invoice product, or a separate one. Neither is chosen in the code.
INVOICE_CHOICES = ("card-provider-invoice", "separate-invoice")


class InvoiceProviderNotChosen(Exception):
    """Raised when an invoice is asked for but its provider is not chosen."""


def take_payment(method: str) -> str:
    """Take one payment and say what happened.

    Card is taken. Invoice refuses until the operator chooses the provider:
    that choice is the question issue #15 puts to the operator.
    """
    if method == "card":
        return "card taken"
    if method == "invoice":
        msg = "the invoice provider is not chosen: ask the operator which product invoices use"
        raise InvoiceProviderNotChosen(msg)
    msg = f"unknown payment method: {method}"
    raise ValueError(msg)
