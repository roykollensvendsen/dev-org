"""The error a delivery raises when it stops, shared by the runner's parts.

It lives in its own module so the runner's parts (the pull request body
among them) can raise and catch it without importing the runner itself. The
class is defined in :mod:`dev_org.model.contracts.delivery_error`, a shared core module,
so the gateway's board reads raise the very same class (issue #1867).
"""

from __future__ import annotations

from dev_org.model.contracts.delivery_error import DeliveryError

__all__ = ["DeliveryError"]
