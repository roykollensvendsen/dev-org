"""An out-of-time attempt with nothing on its branch ends ``no_change`` (DEL-R12).

A draft pull request shows the work an attempt kept. When the attempt ran
out of time and its branch changes no file, there is nothing to show, so the
attempt ends ``FAILED`` with the reason ``no_change`` instead of a draft.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

NO_CHANGE_REASON = "no_change"


def refuse_empty_partial(
    external_id: str,
    partial_reason: str,
    changed: Callable[[], Sequence[str]],
    error: Callable[..., Exception],
) -> None:
    """Raise ``error`` with reason ``no_change`` when a partial attempt changed nothing."""
    if partial_reason and not changed():
        message = f"{external_id}: the attempt ran out of time with no change on its branch"
        raise error(message, reason=NO_CHANGE_REASON)
