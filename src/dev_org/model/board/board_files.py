"""Board file rules: which files an issue expects to change, and overlap.

An issue names the files its delivery may touch under ``## Expected files``;
two open deliveries must not touch the same file at once (issue #335). This
module holds those rules in one place, apart from the board's selection
(issue #2143); callers import the rules from here, not through the board
(issue #4863). The files a branch really changed arrive as data on the
issue, which reads its own ``## Actual files``, so these rules, and the
board that leans on them, never reach the module that writes that section
(issue #5309).

The rules read an issue through ``FileHolder``, the five fields they need,
so this module does not import the board's issue type and the two modules
form no import cycle.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, Self

from dev_org.model.slices.slice_parser import parse_issue

if TYPE_CHECKING:
    import collections.abc

#: The body heading (or line) whose bullet list names the files a delivery
#: may touch. A ready issue must name them so the loop and the work are
#: scoped, mirroring the "affects"/expected-file declarations the parallel
#: and review work depends on.
EXPECTED_FILES_MARKER = "Expected files"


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
    def actual_files(self) -> frozenset[str]:
        """The files the branch really changed, as the issue read them."""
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
    if issue.has_open_pr and issue.actual_files:
        return issue.actual_files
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
    return shared_file(one, other) is not None


def shared_file(one: collections.abc.Iterable[str], other: collections.abc.Iterable[str]) -> str | None:
    """The first path two file lists share, the file rather than its folder, or None.

    The lists are walked in sorted order, so the same two lists always name the same path.
    """
    others = sorted(other)
    pairs = ((a, b) for a in sorted(one) for b in others if _paths_overlap(a, b))
    return next((max(a, b, key=len) for a, b in pairs), None)


class HeldFiles(frozenset[str]):
    """The files a delivery in flight holds, with the issue that holds them (issue #5405).

    It is a plain file set to every reader, so the loop's list of held files
    keeps its shape; only a skip reason reads ``holder`` to name the issue.
    """

    holder: str
    session: str

    def __new__(cls, files: collections.abc.Iterable[str], holder: str = "", session: str = "") -> Self:
        """A file set that remembers the issue holding it, and the session working on it, if named."""
        held = super().__new__(cls, files)
        held.holder = holder
        held.session = session
        return held


def held_files(files: collections.abc.Iterable[str], *, holder: str) -> HeldFiles:
    """The files ``holder``'s delivery holds while it is in flight."""
    return HeldFiles(files, holder)


def held_by_sessions(
    issues: collections.abc.Iterable[FileHolder], sessions: collections.abc.Mapping[str, str]
) -> list[HeldFiles]:
    """The declared files of each issue a live session holds, naming that session (issue #5438).

    A flow diagnosis session holds its issue before any branch or pull request
    exists, so these files count as in flight, the same as a picked delivery's.
    """
    held = [issue for issue in issues if issue.external_id in sessions]
    return [
        HeldFiles(declared_files(issue), issue.external_id, sessions[issue.external_id]) for issue in held
    ]


class PrFileHolder(FileHolder, Protocol):
    """A board issue that also carries the files GitHub reports its open pull requests changed."""

    @property
    def pr_files(self) -> frozenset[str]:
        """The changed files of the open pull requests that hold the issue."""
        ...


def held_by_open_prs(issues: collections.abc.Iterable[PrFileHolder]) -> list[HeldFiles]:
    """The files each open pull request with no ``## Actual files`` on its issue changed (issue #6101).

    The loop writes ``## Actual files`` only for its own deliveries, so a pull
    request a person's session opened held just its issue's guess. On 30.12
    PR #6032 held one file and the loop started issue #6090 on four of its others.
    """
    holding = [issue for issue in issues if issue.has_open_pr and not issue.actual_files]
    return [
        HeldFiles(issue.pr_files, f"{issue.external_id}'s open PR") for issue in holding if issue.pr_files
    ]


class BranchFileHolder(FileHolder, Protocol):
    """A board issue that also carries the files its pushed branch with no pull request changed."""

    @property
    def branch_files(self) -> frozenset[str]:
        """The files its pushed ``devorg/`` branch changed while no pull request came from it."""
        ...


class BranchFiles(frozenset[str]):
    """The files a pushed branch with no pull request changed, with the branch's name (issue #6869).

    Every reader sees a plain file set; only the skip reason reads ``branch``.
    """

    branch: str

    def __new__(cls, files: collections.abc.Iterable[str], branch: str = "") -> Self:
        """A file set that remembers the branch that changed it."""
        held = super().__new__(cls, files)
        held.branch = branch
        return held


def branch_of(files: frozenset[str]) -> str:
    """The branch that changed a file set, or empty when the set does not name one."""
    return getattr(files, "branch", "")


def _branch_words(other: BranchFileHolder) -> str:
    """The holding branch as a skip reason names it: its issue, and its name when known."""
    words = f"#{other.external_id}'s pushed branch"
    branch = branch_of(other.branch_files)
    return f"{words} {branch}" if branch else words


def branch_hold_reason(issue: FileHolder, board: collections.abc.Iterable[BranchFileHolder]) -> str | None:
    """Why another issue's pushed branch with no pull request holds this one, or None (issue #6854).

    BOARD-R16 and DEL-R15: such a branch holds its files until it merges or
    closes. The branch's own issue is never held by it, so its next attempt may
    continue the branch.
    """
    mine = declared_files(issue)
    for other in board:
        if other.external_id == issue.external_id or not other.branch_files:
            continue
        path = shared_file(mine, other.branch_files)
        if path is not None:
            return f"its expected files overlap {_branch_words(other)} with no PR: {path}"
    return None


def hold_for_branches[T: FileHolder](
    candidates: list[T],
    board: collections.abc.Sequence[BranchFileHolder],
    on_skip: collections.abc.Callable[[T, str], None],
) -> list[T]:
    """The candidates no other issue's bare pushed branch holds; each one left out is named."""
    kept: list[T] = []
    for issue in candidates:
        reason = branch_hold_reason(issue, board)
        if reason is None:
            kept.append(issue)
        else:
            on_skip(issue, reason)
    return kept


def holder_of(files: frozenset[str]) -> str:
    """The issue holding a file set in flight, or empty when nobody recorded it."""
    return getattr(files, "holder", "")


#: The skip reason for a candidate that shares a file with a running delivery.
IN_FLIGHT = "its expected files overlap a delivery in flight"


def in_flight_reason(held: frozenset[str], path: str) -> str:
    """The skip reason, naming the issue in flight and the file it shares (issue #5405)."""
    holder = holder_of(held)
    by = f"#{holder} holds" if holder else "it holds"
    session = getattr(held, "session", "")
    return f"{IN_FLIGHT}: {by} {path}" + (f" ({session})" if session else "")


#: The most lines an expert may hold (MOD-R8): a module's ``AGENTS.md`` under
#: ``src/`` or a domain's ``experts/<domain>.md`` (issue #1461). The guard
#: test and the pre-commit hook read this same line.
EXPERT_LIMIT = 60


def full_expert_reasons(expert_lines: collections.abc.Mapping[str, int]) -> list[str]:
    """One reason per named expert already at or over the limit, saying what to do instead.

    An issue whose criterion names a full expert can only end in a red check,
    so the ready check refuses it (issue #2525).
    """
    return [
        f"{path} already holds {lines} lines (the limit is {EXPERT_LIMIT}): put the detail "
        "in the pull request or a design note, and leave at most one line in the expert pointing to it"
        for path, lines in expert_lines.items()
        if lines >= EXPERT_LIMIT
    ]
