"""Remove only what dev-org's record proves its own, and write down the rest (DEL-R36, BOX-R1).

The loop's start-up clean-up removes leftover working copies and branches.
Before issue #5853 it removed them without a word, so nobody could tell
afterwards what a clean-up touched. ``RecordedCleanup`` stands between the
clean-up and the removal: it removes a working copy or a branch only when the
record of what dev-org created (issue #5813) proves it, notes every removal,
and names each thing it kept with the reason. ``payload`` is the one
``cleanup.done`` record a clean-up writes, even when it removed nothing.
"""

from __future__ import annotations

import pathlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.branches import issue_number_from_branch
from dev_org.core.workspace import housekeeping
from dev_org.state import forms
from dev_org.state.created_things import LOCAL_BRANCH, WORKING_COPY, CreatedThings

if TYPE_CHECKING:
    from collections.abc import Callable

#: The reasons a thing is kept, as the ``left_alone`` entries name them.
NO_RECORD = "no_record"
OUTSIDE_WORK_FOLDER = "outside_work_folder"
NOT_REMOVED = "not_removed"


@dataclass
class CleanupReport:
    """What one clean-up removed, and what it left alone and why."""

    removed: list[dict[str, str]] = field(default_factory=list)
    left_alone: list[dict[str, str]] = field(default_factory=list)

    def payload(self) -> dict[str, object]:
        """The ``cleanup.done`` payload: both lists, and who made what was removed."""
        return {"removed": list(self.removed), "left_alone": list(self.left_alone), "created_by": "@devorg"}


@dataclass
class RecordedCleanup:
    """The clean-up's removals of working copies and branches, each one checked and noted.

    ``repo`` is the shared clone. ``created`` is the record of what dev-org
    made; by default the one in the state folder. ``worktrees`` lists the
    clone's ``(path, branch)`` pairs, so a working copy's issue can be read
    from its branch. ``start`` begins a new clean-up with empty lists.
    """

    repo: str
    created: CreatedThings | None = None
    worktrees: Callable[[str], list[tuple[str, str]]] = housekeeping.worktree_list
    report: CleanupReport = field(default_factory=CleanupReport)

    def start(self) -> None:
        """Begin a new clean-up: nothing removed or left alone yet."""
        self.report = CleanupReport()

    def _record(self) -> CreatedThings:
        return self.created if self.created is not None else CreatedThings(forms.state_dir())

    def _owns(self, kind: str, branch: str, identifier: str) -> bool:
        issue = issue_number_from_branch(branch) or ""
        return self._record().owns(kind, issue, identifier)

    def _leave(self, kind: str, name: str, reason: str) -> None:
        self.report.left_alone.append({"kind": kind, "name": name, "reason": reason})

    def remove_worktree(self, path: str) -> None:
        """Remove a leftover working copy only when the record proves dev-org made it.

        The shared checkout itself is never a leftover, so it is not named.
        """
        if pathlib.Path(path).resolve() == pathlib.Path(self.repo).resolve():
            return
        branch = dict(self.worktrees(self.repo)).get(path, "")
        if not forms.is_delivery_worktree(pathlib.Path(path)):
            self._leave("worktree", path, OUTSIDE_WORK_FOLDER)
        elif not self._owns(WORKING_COPY, branch, path):
            self._leave("worktree", path, NO_RECORD)
        elif housekeeping.remove_worktree(self.repo, path):
            self.report.removed.append({"kind": "worktree", "name": path})
        else:
            self._leave("worktree", path, NOT_REMOVED)

    def discard_branch(self, branch: str) -> None:
        """Delete a leftover local branch only when the record proves dev-org made it."""
        if not self._owns(LOCAL_BRANCH, branch, branch):
            self._leave("local_branch", branch, NO_RECORD)
        elif housekeeping.discard_branch(self.repo, branch):
            self.report.removed.append({"kind": "local_branch", "name": branch})
        else:
            self._leave("local_branch", branch, NOT_REMOVED)


__all__ = ["NOT_REMOVED", "NO_RECORD", "OUTSIDE_WORK_FOLDER", "CleanupReport", "RecordedCleanup"]
