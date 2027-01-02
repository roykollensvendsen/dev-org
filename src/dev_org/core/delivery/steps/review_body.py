"""Which pull request bodies a review asking for changes writes again (GIT-R17, GIT-R28, issue #6831).

GIT-R17 asks for the body again when dev-org reads a review that asks for
changes. The merge pass already marks a pull request the operator's unanswered
change request holds (``change_request`` in its snapshot, issue #6819); such a
pull request, when dev-org opened it, gets line 2 below, so the body no longer
says it is ready while it waits for rework. A review that approves or only
comments, or one by another login, sets no ``change_request`` and leaves the
body alone. The merge pass's wiring writes the line.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.model.names.branches import is_delivery_branch

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: Line 2 while the operator's change request waits for a new attempt (GIT-R12).
CHANGES_ASKED_NEED = "Needs you: nothing. Your review asked for changes; dev-org reworks it."


def asked_changes(snapshots: Iterable[Mapping[str, object]]) -> list[str]:
    """The numbers of dev-org's pull requests the operator's unanswered change request holds."""
    return [
        str(snapshot.get("number") or "")
        for snapshot in snapshots
        if snapshot.get("change_request") and is_delivery_branch(str(snapshot.get("branch") or ""))
    ]


__all__ = ["CHANGES_ASKED_NEED", "asked_changes"]
