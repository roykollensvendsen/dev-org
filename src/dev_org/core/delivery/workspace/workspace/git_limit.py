"""How long one git call of the workspace may run (DEL-R51, issue #5049).

A git call that hangs while a working copy is created, rebased or removed
would hold a delivery lane for good. Every git call under this folder passes
``GIT_TIMEOUT`` and, when it runs out, says so in a ``DeliveryError``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.model.contracts.delivery_error import DeliveryError

if TYPE_CHECKING:
    import subprocess

#: The seconds one git call of the workspace may run before it is stopped.
GIT_TIMEOUT = 120


def timed_out(error: subprocess.TimeoutExpired) -> DeliveryError:
    """The delivery error for a git call that ran past ``GIT_TIMEOUT``."""
    command = error.cmd if isinstance(error.cmd, str) else " ".join(map(str, error.cmd))
    return DeliveryError(f"git call `{command}` ran past its time limit of {error.timeout:g} s")
