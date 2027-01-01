"""The running checkout's position, a small shared type the loop and the probes name.

The board loop refuses to start when the checkout it runs from is behind the
remote's main branch, and the staleness probes (``dev_org.service.loop.checkout_staleness``)
report that position. Both agree on this one frozen value, so the shared type
sits here in the core's common part and depends on nothing (ADR-DEV-012: the
core defines the contract, never how it is read). It used to live inside the
board loop, which made the stable staleness probe lean on one of the most often
changed parts of the core.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CheckoutStatus:
    """The running checkout's position against ``origin/main`` (t-GH-441).

    The loop refuses to start when the checkout it runs from is behind the
    remote's main branch: it would deliver what the operator marked ready
    under rules it no longer has (the 2026-12-05 night, when a resurrected
    loop picked non-``ready`` issues from a checkout 45 commits behind).
    ``head`` is the commit the checkout has and ``needed`` the one the
    remote's main branch now is; both are short shas for the operator.
    """

    head: str
    needed: str
    behind: bool
