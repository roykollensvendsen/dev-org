"""What runs after a delivery opened or updated its pull request (issue #1428).

The delivery itself ends when its pull request is open. A step that follows,
such as posting pictures of the view, is chosen by the caller and reached
here only through ``AfterOpened``, so the core never learns which forge or
which tool does the work (ADR-DEV-012). The delivery module stays as it is.
"""

from __future__ import annotations

from typing import Protocol


class AfterOpened(Protocol):
    """A step that runs once a delivery has opened or updated a pull request."""

    def __call__(self, *, pr: str, head: str) -> None:
        """Act on pull request ``pr`` whose branch now stands at commit ``head``."""
        ...


class Delivers(Protocol):
    """The one call of the delivery runner this module needs."""

    def deliver(self, *, external_id: str, attempt_id: str | None = None) -> dict[str, object]:
        """Deliver one issue and return what it did."""
        ...


def nothing_after(*, pr: str, head: str) -> None:
    """The step for a forge that offers none: nothing runs after the delivery."""
    del pr, head


def no_step(checkout: object, trace: object) -> AfterOpened:
    """Stand in for a forge that makes no step after a delivery: ``nothing_after``."""
    del checkout, trace
    return nothing_after


def deliver_then(
    runner: Delivers, after: AfterOpened, *, external_id: str, attempt_id: str | None = None
) -> dict[str, object]:
    """Deliver the issue, then run ``after`` when a pull request was opened.

    A delivery that raised opened nothing, so ``after`` never runs for it.
    """
    result = runner.deliver(external_id=external_id, attempt_id=attempt_id)
    pr, head = result.get("pr"), result.get("verified_head")
    if pr and head:
        after(pr=str(pr), head=str(head))
    return result
