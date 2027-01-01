"""Write the files a delivery's branch really changed onto its issue.

:mod:`dev_org.model.results.actual_files` reads and builds the ``## Actual files``
section as plain text; this module writes it through a board gateway. The
write stands apart so the text rules import nothing, and the file rules of
:mod:`dev_org.model.board.board_files` can lean on them without leaning on the
board's errors (issue #4890).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.model.board.board_states import BoardUnreadableError, BoardWriteError
from dev_org.model.results.actual_files import with_actual_files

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
    except BoardWriteError, BoardUnreadableError, OSError, RuntimeError, ValueError:  # best effort
        # The log carries the traceback, so the failure is seen, not swallowed.
        _LOG.exception("could not write the actual files onto issue %s", external_id)
        return False
    return True
