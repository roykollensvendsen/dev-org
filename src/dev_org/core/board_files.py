"""Board file rules: which files an issue expects to change, and overlap.

An issue names the files its delivery may touch under ``## Expected files``;
two open deliveries must not touch the same file at once (issue #335). This
module holds those rules in one place, apart from the board's selection
(issue #2143); callers import the rules from here, not through the board
(issue #4863). It also reads the ``## Actual files`` section that
``dev_org.core.actual_files`` writes, so the rules depend on nothing less
stable than themselves.

The rules read an issue through ``FileHolder``, the four fields they need,
so this module does not import the board's issue type and the two modules
form no import cycle.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from dev_org.core.slice_parser import parse_issue

if TYPE_CHECKING:
    import collections.abc

#: The body heading (or line) whose bullet list names the files a delivery
#: may touch. A ready issue must name them so the loop and the work are
#: scoped, mirroring the "affects"/expected-file declarations the parallel
#: and review work depends on.
EXPECTED_FILES_MARKER = "Expected files"

#: The heading of the section dev-org writes on a delivered issue: the files
#: its branch really changed (issue #544). Written by dev_org.core.actual_files.
ACTUAL_FILES_HEADING = "## Actual files"


def actual_files_span(lines: list[str]) -> tuple[int, int] | None:
    """Where the ``## Actual files`` section starts and ends, or None."""
    for start, line in enumerate(lines):
        if line.strip().casefold() == ACTUAL_FILES_HEADING.casefold():
            end = start + 1
            while end < len(lines) and not lines[end].lstrip().startswith("#"):
                end += 1
            return start, end
    return None


def actual_files(body: str) -> frozenset[str]:
    """The paths an issue's ``## Actual files`` section names, or empty."""
    lines = str(body or "").splitlines()
    span = actual_files_span(lines)
    if span is None:
        return frozenset()
    bullets = (line.strip() for line in lines[span[0] + 1 : span[1]])
    names = (line.lstrip("-* ").strip().strip("`") for line in bullets if line.startswith(("-", "*")))
    return frozenset(name for name in names if name)


class FileHolder(Protocol):
    """The fields of a board issue the file rules read."""

    @property
    def external_id(self) -> str:
        """The issue's number on the board, as text."""
        ...

    @property
    def body(self) -> str:
        """The issue's body, where ``## Expected files`` stands."""
        ...

    @property
    def has_open_pr(self) -> bool:
        """Whether an open pull request holds the issue."""
        ...

    @property
    def has_branch(self) -> bool:
        """Whether a branch already exists for the issue."""
        ...


def has_expected_files(body: str) -> bool:
    """Whether the body carries an "Expected files" list with at least one item.

    A ready issue names the files its delivery may touch, as a bullet list
    under the "Expected files" heading (a GitHub markdown section or a plain
    line, either with one item per file). The list must have at least one
    non-empty bullet; an empty or missing list is not ready.
    """
    return bool(expected_files(body))


def _bullets(lines: collections.abc.Iterable[str]) -> set[str]:
    """The names in the bullet list that opens ``lines``, up to its end."""
    files: set[str] = set()
    for bullet in lines:
        stripped = bullet.strip()
        if not stripped:
            continue
        if stripped.startswith("##") or not stripped.startswith(("-", "*")):
            break
        name = stripped.lstrip("-* ").strip()
        if name:
            files.add(name)
    return files


def expected_files(body: str) -> frozenset[str]:
    """The file names an issue's "Expected files" list declares, or empty.

    The same bullet list ``has_expected_files`` validates, returned as the
    actual file names (bullets stripped, empty bullets dropped), so a caller
    can compare two issues' declared files. An issue whose body declares no
    list yields an empty set: it is not "every file"; it is "nothing was
    declared", which deliberately overlaps nothing (a delivery without a
    declared surface cannot be guarded yet, issue #335).
    """
    lines = body.splitlines()
    for index, line in enumerate(lines):
        if EXPECTED_FILES_MARKER.casefold() in line.casefold():
            return frozenset(_bullets(lines[index + 1 :]))
    return frozenset()


def lane_files(issue: FileHolder) -> frozenset[str]:
    """The files an issue holds for the overlap check between lanes.

    While its pull request is open, the files its branch really changed (the
    ``## Actual files`` dev-org wrote back); otherwise, or when none were
    written, the ``## Expected files`` guess (issue #544).
    """
    if issue.has_open_pr:
        actual = actual_files(issue.body)
        if actual:
            return actual
    return expected_files(issue.body)


def _holds_claim(peer: FileHolder) -> bool:
    """Whether a peer has taken its files: an open PR or a branch."""
    return peer.has_open_pr or peer.has_branch


def overlap_partners(issue: FileHolder, peers: collections.abc.Iterable[FileHolder]) -> list[str]:
    """The external ids of peers that hold a file this one wants.

    Two open deliveries must not touch the same file concurrently (issue
    #335, interference gate). The gate is one-way, not mutual: a peer
    counts only when it actually *holds* a claim on the shared files — an
    open PR on its branch (``has_open_pr``) or a branch that exists
    (``has_branch``). A peer that merely waits (no PR, no branch) does not
    block: it has taken nothing, so the first-claimed file belongs to
    whoever gets picked next, and the loser sees the winner's PR or branch
    on the next round and waits then. Two waiting peers must never freeze
    each other out of a shared file (observed 08.12: #527 blocked by seven
    open issues that only overlapped its declared files; none of them
    moved, and the mutual freeze kept the whole priority chain stuck).
    """
    mine = expected_files(issue.body)
    if not mine:
        return []
    partners: list[str] = []
    for peer in peers:
        if peer.external_id == issue.external_id or not _holds_claim(peer):
            continue
        if mine & lane_files(peer):
            partners.append(peer.external_id)
    return partners


def declared_files(issue: FileHolder) -> frozenset[str]:
    """The expected files the grammar reads from an issue's body."""
    return frozenset(parse_issue(issue.body).expected_files)


def _inside(path: str, folder: str) -> bool:
    """Whether ``folder`` is a directory entry (ending in ``/``) holding ``path``."""
    return folder.endswith("/") and path.startswith(folder)


def _paths_overlap(one: str, other: str) -> bool:
    """Whether two paths name one file, or a directory holds the other."""
    if one == other:
        return True
    return _inside(other, one) or _inside(one, other)


def files_overlap(one: collections.abc.Iterable[str], other: collections.abc.Iterable[str]) -> bool:
    """Whether two file lists share a path, directly or through a directory."""
    others = list(other)
    return any(_paths_overlap(a, b) for a in one for b in others)
