"""Writing a delivery's changed files onto its issue, best effort.

The pure read of an issue's ``## Actual files`` section lives in
:mod:`dev_org.core.actual_files`, which imports nothing from dev-org; the
write path needs the board errors and a gateway, so it stands here (issue
#4327), keeping the read module free of an import that would make the
stable board depend on a less stable one.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.core.actual_files import with_actual_files
from dev_org.core.board_states import BoardUnreadableError, BoardWriteError

if TYPE_CHECKING:
    import collections.abc

_LOG = logging.getLogger(__name__)


@runtime_checkable
class IssueBodyGateway(Protocol):
    """What writing the section needs: read an issue, rewrite its body."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Read one issue's fields (its ``body`` among them)."""
        ...

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Update the owned fields of one issue (here: its body)."""
        ...


def record(gateway: object, external_id: str, files: collections.abc.Iterable[str]) -> bool:
    """Write the branch's changed files onto the issue; best effort.

    Returns whether the body was written. A gateway that cannot read and
    rewrite an issue, an empty file list, or any failure on the way is
    logged and returns False: the delivery never ends because of it.
    """
    names = sorted(set(files))
    if not names or not isinstance(gateway, IssueBodyGateway):
        return False
    try:
        body = str(gateway.read_issue(external_id).get("body") or "")
        updated = with_actual_files(body, names)
        if updated != body:
            gateway.update_issue(external_id, {"body": updated})
    except (BoardWriteError, BoardUnreadableError, OSError, RuntimeError, ValueError):  # best effort
        # The log carries the traceback, so the failure is seen, not swallowed.
        _LOG.exception("could not write the actual files onto issue %s", external_id)
        return False
    return True


__all__ = [
    "IssueBodyGateway",
    "record",
]