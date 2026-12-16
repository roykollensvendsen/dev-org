"""A passing retry turns its kept draft ready for review (issue #1158).

A failed attempt keeps its draft pull request open (issue #942). When a
later attempt on the same branch passes, opening a pull request returns the
existing draft untouched, so the draft kept the first attempt's text and
stayed a draft even though the trace said it was ready. Now the passing
attempt writes its own text over the draft's, takes the partial labels off,
and marks the pull request ready. Only a gateway that confirms each step lets
the attempt record the pull request as ready; a refusal ends the attempt with
its reason and leaves the draft.

This module is pure policy over a contract: it names what it needs from the
gateway, never how GitHub does it (ADR-DEV-012).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.core.labels import NEEDS_SPLIT_LABEL, PARTIAL_LABEL

#: The labels a draft carried that a ready pull request must not keep (GIT-R20).
DRAFT_LABELS = (PARTIAL_LABEL, NEEDS_SPLIT_LABEL)

if TYPE_CHECKING:
    from collections.abc import Callable


@runtime_checkable
class DraftPromoter(Protocol):
    """What turning a kept draft ready needs from the gateway."""

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Replace the body of pull request ``pr`` with ``body``."""
        ...

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        """Take the named labels off pull request ``pr``."""
        ...

    def mark_pr_ready(self, pr: str) -> None:
        """Take ``pr`` out of draft; raise unless GitHub then shows it ready."""
        ...


def promote(gateway: object, *, pr: str, body: str, labels: tuple[str, ...] = DRAFT_LABELS) -> str | None:
    """Rewrite a kept draft's text and mark it ready; the refusal's reason, or None.

    The text is written first, so a pull request that turns ready always
    carries this attempt's result and its closing line. Any refused step
    stops here, and the pull request stays a draft.
    """
    if not isinstance(gateway, DraftPromoter):
        return f"the gateway cannot turn draft pull request {pr} ready"
    steps: tuple[tuple[str, Callable[[], None]], ...] = (
        ("rewrite the text of", lambda: gateway.edit_pr_body(pr=pr, body=body)),
        ("remove the draft labels from", lambda: gateway.remove_pr_labels(pr, labels)),
        ("mark ready", lambda: gateway.mark_pr_ready(pr)),
    )
    for name, step in steps:
        try:
            step()
        except (OSError, RuntimeError, ValueError, TypeError) as error:
            return f"GitHub refused to {name} pull request {pr}; it stays a draft: {error}"
    return None


def require_ready(gateway: object, pr: str | None, body: str, error: type[Exception]) -> None:
    """Turn ``pr`` ready or raise ``error`` with the refusal's reason; None has nothing to turn."""
    why = promote(gateway, pr=pr, body=body) if pr else None
    if why:
        raise error(why)
