"""Epic bootstrap: create an epic only if its marker does not already exist.

Implements issue #120 (epic #116): the observability epic was created twice
(#109 and #110) with the identical ``dev-org-bootstrap:observability`` marker
and title. The creation path did not check whether the marker already
existed, so the board briefly carried a duplicate epic that had to be closed
by hand.

This service makes epic creation idempotent: given the marker name, it
searches the board's open issues for an existing ``dev-org-bootstrap:<name>``
marker. A duplicate attempt is refused with the existing issue's number, so
the board cannot carry two epics from one bootstrap. The board read is the
``BoardAdapter`` contract (external_id + body), and creation is injected as
a callable, so the service is testable without a live board and never names
an adapter (ADR-DEV-012).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Callable

#: The marker that ties an epic to its bootstrap origin, in the issue body.
MARKER = "dev-org-bootstrap:"


@runtime_checkable
class EpicBoard(Protocol):
    """The board surface bootstrap needs: open issues with their bodies."""

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return open issues as the common work model (external_id + body)."""
        ...


class DuplicateEpicError(RuntimeError):
    """The epic's bootstrap marker already exists on the board.

    The message names the existing issue so a human can act instead of
    creating a second copy.
    """


class EpicBootstrap:
    """Create one epic per bootstrap marker, idempotently.

    ``board`` supplies the open issues (the ``BoardAdapter`` contract);
    ``create`` runs the actual creation and returns the new issue number.
    The service never names an adapter or engine: it only reads the common
    work model and delegates creation to the caller.
    """

    def __init__(
        self,
        *,
        board: EpicBoard,
        create: Callable[[str, str], str],
    ) -> None:
        """Bind the bootstrap to the board read and the creation callable."""
        self.board = board
        self.create = create

    def ensure_epic(self, *, marker_name: str, title: str, body: str) -> tuple[str, str]:
        """Return ``(status, number_or_reason)`` for one epic bootstrap.

        When an open issue already carries ``dev-org-bootstrap:<name>``, the
        attempt is refused with the existing issue's number (a duplicate is
        never created). Otherwise the epic is created and its number returned
        as ``created``.
        """
        existing = self._find_marker(marker_name)
        if existing is not None:
            msg = f"epic marker '{MARKER}{marker_name}' already exists on issue {existing}"
            raise DuplicateEpicError(msg)
        number = self.create(title, body)
        return ("created", number)

    def _find_marker(self, marker_name: str) -> str | None:
        """The number of an open issue carrying the marker, or None."""
        wanted = f"{MARKER}{marker_name}"
        for issue in self.board.fetch_changes():
            body = str(issue.get("body") or "")
            external_id = str(issue.get("external_id") or "")
            if wanted in body:
                return external_id
        return None


__all__ = ["MARKER", "DuplicateEpicError", "EpicBoard", "EpicBootstrap"]
