"""Stop picking an issue whose work is already on main (issue #1801).

An attempt that ends on GitHub's 422 "No commits between main and the
branch" changed nothing, because the work it was asked for is already on
main, often delivered under a duplicate issue. Retrying it spends a lane and
fails the same way (issues #1550 and #1586 were attempted 20 times). This
module decides when the evidence is enough: the engine's own notes (or the
PR-body reviewer) say the work is on main, or two such ends came in a row.
It then comments with the evidence, takes ``ready`` off, and, when a closed
issue's merged PR touched the same expected files, names that issue and
closes this one as its duplicate; a person can reopen it.

The core knows only the board's contract (:class:`BoardActions`); which
adapter comments and labels is the caller's choice (ADR-DEV-012).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from dev_org.model.board.board_files import declared_files

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.model.board.board import BoardIssue

#: GitHub's 422 when a branch adds no commit on top of main.
NO_COMMITS = re.compile(r"No commits between", re.IGNORECASE)
#: How an engine's notes or the PR-body reviewer say the work already landed.
ON_MAIN_NOTE = re.compile(
    r"already (?:on|in|merged (?:in|into|on)) (?:origin/)?main|already (?:delivered|implemented|merged)",
    re.IGNORECASE,
)
#: A commit id the engine named in its notes.
COMMIT_ID = re.compile(r"\b[0-9a-f]{7,40}\b")
#: Two no-commit ends in a row are enough without the engine's note.
STOP_AFTER = 2


@dataclass(frozen=True)
class MergedWork:
    """A closed issue and the files its merged pull request touched."""

    issue: int
    pr: int
    files: frozenset[str]


@dataclass(frozen=True)
class Verdict:
    """The decision to stop picking one issue, with its evidence."""

    external_id: str
    error: str
    commit: str | None
    duplicate: MergedWork | None

    def comment(self) -> str:
        """The board comment that names the evidence in plain words."""
        lines = [
            "This issue's work looks already on main, so the loop stops picking it.",
            f"- The attempt ended on GitHub's 422: `{self.error.strip()}`",
        ]
        if self.commit:
            lines.append(f"- The engine named commit `{self.commit}` as carrying the work.")
        if self.duplicate is not None:
            lines.append(
                f"- Likely a duplicate of issue #{self.duplicate.issue}: its merged PR "
                f"#{self.duplicate.pr} touched the same expected files."
            )
            lines.append("Closed as a duplicate; reopen it if the work is not done.")
        else:
            lines.append("`ready` is taken off; put it back if the work is not done.")
        return "\n".join(lines)


class BoardActions(Protocol):
    """What the loop needs from the board to act on a verdict."""

    def comment(self, external_id: str, body: str) -> None:
        """Post ``body`` as a comment on the issue."""

    def remove_label(self, external_id: str, label: str) -> None:
        """Take ``label`` off the issue."""

    def close_as_duplicate(self, external_id: str, of_issue: int) -> None:
        """Close the issue as a duplicate of issue ``of_issue``; a person may reopen it."""


def engine_commit(notes: str) -> str | None:
    """The commit the engine named beside its "already on main" note, or None."""
    if not ON_MAIN_NOTE.search(notes):
        return None
    match = COMMIT_ID.search(notes)
    return match[0] if match else ""


def likely_duplicate(expected: Iterable[str], merged: Iterable[MergedWork]) -> MergedWork | None:
    """The closed issue whose merged PR touched the most of the expected files."""
    wanted = frozenset(expected)
    best: MergedWork | None = None
    best_overlap = 0
    for work in merged:
        overlap = len(wanted & work.files)
        if overlap > best_overlap:
            best, best_overlap = work, overlap
    return best


@dataclass
class AlreadyOnMain:
    """Counts no-commit ends per issue and acts once the evidence is enough."""

    board: BoardActions
    merged_work: Iterable[MergedWork] | None = None
    streak: dict[str, int] = field(default_factory=dict)
    stopped: set[str] = field(default_factory=set)

    def consider(self, external_id: str, error: str, notes: str, expected: Iterable[str]) -> Verdict | None:
        """Account one ended attempt; act and return the verdict when it is enough."""
        if not NO_COMMITS.search(error):
            self.streak.pop(external_id, None)
            return None
        count = self.streak.get(external_id, 0) + 1
        self.streak[external_id] = count
        commit = engine_commit(notes)
        if commit is None and count < STOP_AFTER:
            return None
        duplicate = likely_duplicate(expected, self.merged_work or ())
        verdict = Verdict(external_id, error, commit or None, duplicate)
        self.board.comment(external_id, verdict.comment())
        self.board.remove_label(external_id, "ready")
        if duplicate is not None:
            self.board.close_as_duplicate(external_id, duplicate.issue)
        self.stopped.add(external_id)
        return verdict


#: The failure reason the loop parks an issue with once its work is on main.
ON_MAIN = "already_on_main"


def on_main_reason(stop: AlreadyOnMain | None, issue: BoardIssue, error: Exception) -> str | None:
    """:data:`ON_MAIN` when ``stop`` acted on this failed attempt, else None."""
    text = str(error)
    if stop is None or stop.consider(issue.external_id, text, text, declared_files(issue)) is None:
        return None
    return ON_MAIN
