"""The error a delivery raises when it stops, low enough for every layer to raise.

It sits among the shared core modules, importing nothing, so a gateway read
that stops a delivery (the board read, issue #1867) can raise it without
importing the delivery runner above it. ``dev_org.core.delivery.errors``
offers the same class under its old name.
"""

from __future__ import annotations


class DeliveryError(RuntimeError):
    """The delivery did not complete; the message says where it stopped.

    ``reason`` is the failure's code the loop reads off the exception
    (t-GH-752): a code in the loop's deterministic set parks the issue with a
    named ``loop.parked``, a transient code earns a retry, and ``None`` (the
    default) leaves the failure exactly as it was before. Only a delivery that
    wants the loop to tell one failure from another names it.
    """

    def __init__(self, message: str, *, reason: str | None = None) -> None:
        """Bind the message and the optional reason code the loop may read."""
        super().__init__(message)
        self.reason = reason


__all__ = ["DeliveryError"]
