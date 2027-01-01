"""The groomer joins small ready issues in the same module into one (issue #5775).

On 29 December main took 302 changes, most under 71 lines, and each pull
request paid the same fixed cost in checks. Two or three small ready issues
that name the same module and share an expected file can be one delivery.

An issue may join when it is labelled ``ready``, depends on nothing open,
and no pull request, branch or person holds it. It never joins when it is
labelled ``prio:1`` (a fix that unblocks the flow ships alone, at once, as
the owner decided on 29 December) or ``type:epic``. A group holds at most
three issues and at most three acceptance criteria in total; each issue in
it shares a module and an expected file with an issue already in the group.

The joined issue keeps every criterion, names the issues it replaces, and
each of those is closed as ``not planned`` with a comment naming it. This
module decides and writes the text; the board is whatever the caller hands
in, so nothing here calls GitHub.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence

    Emit = Callable[[str, dict[str, object]], None]

READY_LABEL = "ready"
#: Labels that keep an issue out of any join.
NEVER_JOIN = frozenset({"prio:1", "type:epic", "needs:human"})
#: Labels the joined issue does not inherit from the issues it replaces.
NOT_CARRIED = frozenset({"needs:split"})
MAX_ISSUES = 3
MAX_CRITERIA = 3
#: The most joins one groom round files.
MAX_JOINS = 2
_HEADING = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
_CRITERION = re.compile(r"^\s*-\s*\[[ xX]\]\s*(?:\d+\.\s*)?(.+?)\s*$")
_BULLET = re.compile(r"^\s*[-*]\s+`?([^`\s]+)`?")
_MODULE = re.compile(r"^src/(dev_org/[a-z0-9_]+)/")


class JoinIssue(Protocol):
    """The part of an open issue a join reads; the core's board issue has it."""

    @property
    def external_id(self) -> str:
        """The issue's id, such as ``GH-12``."""
        ...

    @property
    def title(self) -> str:
        """The issue's title."""
        ...

    @property
    def labels(self) -> frozenset[str]:
        """The issue's labels."""
        ...

    @property
    def body(self) -> str:
        """The issue's body."""
        ...

    @property
    def has_open_pr(self) -> bool:
        """Whether an open pull request holds the issue."""
        ...

    @property
    def has_branch(self) -> bool:
        """Whether a running attempt's branch holds the issue."""
        ...

    @property
    def dependencies(self) -> Mapping[str, str]:
        """Issue number to state, for the issues under ``## Depends on``."""
        ...


class JoinBoard(Protocol):
    """The part of the board a join needs: file the joined issue, close the ones it replaces."""

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        """File an issue; return its number."""
        ...

    def close_as_not_planned(self, external_id: str, comment: str) -> None:
        """Comment on the issue, then close it as ``not planned``."""
        ...


@dataclass(frozen=True)
class Slice:
    """One issue as a join sees it: its criteria, expected files and modules."""

    issue: JoinIssue
    criteria: tuple[str, ...]
    files: frozenset[str]

    @property
    def modules(self) -> frozenset[str]:
        """The source modules the expected files lie in, such as ``dev_org/foundation/archive/backlog``."""
        return frozenset(found.group(1) for path in self.files if (found := _MODULE.match(path)))

    @property
    def number(self) -> int:
        """The issue's number, or 0 when its id carries none."""
        digits = self.issue.external_id.removeprefix("GH-")
        return int(digits) if digits.isdigit() else 0


def sections(body: str) -> dict[str, list[str]]:
    """Each ``## heading`` of a body, in lower case, and the lines under it."""
    found: dict[str, list[str]] = {}
    marks = list(_HEADING.finditer(body))
    for index, mark in enumerate(marks):
        end = marks[index + 1].start() if index + 1 < len(marks) else len(body)
        found[mark.group(1).lower()] = body[mark.end() : end].splitlines()
    return found


def read_slice(issue: JoinIssue) -> Slice:
    """The issue's criteria and expected files, read from its body."""
    parts = sections(issue.body)
    criteria = [
        found.group(1) for line in parts.get("acceptance criteria", []) if (found := _CRITERION.match(line))
    ]
    files = [found.group(1) for line in parts.get("expected files", []) if (found := _BULLET.match(line))]
    return Slice(issue, tuple(criteria), frozenset(files))


def _held(issue: JoinIssue, running: Collection[str]) -> bool:
    """Whether work or a person holds the issue, or it waits on an open issue."""
    if issue.has_open_pr or issue.has_branch or issue.external_id in running:
        return True
    return "open" in issue.dependencies.values()


def joinable(issue: JoinIssue, running: Collection[str] = ()) -> bool:
    """Whether the issue may join: ready, free, depending on nothing open, never ``prio:1`` or an epic."""
    if READY_LABEL not in issue.labels or issue.labels & NEVER_JOIN:
        return False
    return not _held(issue, running)


def _fits(group: list[Slice], candidate: Slice) -> bool:
    """Whether the candidate may join the group under the size and overlap rules."""
    if len(group) >= MAX_ISSUES:
        return False
    if sum(len(member.criteria) for member in group) + len(candidate.criteria) > MAX_CRITERIA:
        return False
    return any(_overlaps(member, candidate) for member in group)


def _overlaps(first: Slice, second: Slice) -> bool:
    """Whether two slices name the same module and share an expected file."""
    return bool(first.modules & second.modules) and bool(first.files & second.files)


def _place(groups: list[list[Slice]], candidate: Slice) -> None:
    """Add the candidate to the first group it fits, or start a group of its own."""
    for group in groups:
        if _fits(group, candidate):
            group.append(candidate)
            return
    groups.append([candidate])


def joins(issues: Sequence[JoinIssue], running: Collection[str] = ()) -> list[list[Slice]]:
    """The groups of two or three issues to join, oldest issue first in each."""
    candidates = sorted(
        (read_slice(issue) for issue in issues if joinable(issue, running)), key=lambda s: s.number
    )
    groups: list[list[Slice]] = []
    for candidate in candidates:
        if candidate.criteria and candidate.modules:
            _place(groups, candidate)
    return [group for group in groups if len(group) > 1]


def _ref(member: Slice) -> str:
    return f"issue #{member.number}"


def joined_title(group: Sequence[Slice]) -> str:
    """The joined issue's title: the oldest issue's title, naming the others it takes in."""
    others = " and ".join(f"#{member.number}" for member in group[1:])
    return f"{group[0].issue.title} (joined with {others})"


def joined_body(group: Sequence[Slice]) -> str:
    """The joined issue's body: why, every criterion with its origin, every expected file."""
    refs = ", ".join(_ref(member) for member in group)
    criteria = [f"- [ ] {n}. {text} (from {_ref(m)})" for n, (m, text) in enumerate(_criteria(group), 1)]
    files = sorted({path for member in group for path in member.files})
    why = (
        f"The groomer joined {refs} into one delivery (issue #5775): they name the same module and share "
        "an expected file, and each is too small to pay for a pull request of its own."
    )
    return "\n".join([
        "## Why", "", why, "",
        "## Acceptance criteria", "", *criteria, "",
        "## Expected files", "", *(f"- {path}" for path in files), "",
        "## Depends on", "", "- nothing", "",
    ])  # fmt: skip


def _criteria(group: Sequence[Slice]) -> list[tuple[Slice, str]]:
    return [(member, text) for member in group for text in member.criteria]


def joined_labels(group: Sequence[Slice]) -> list[str]:
    """The labels every replaced issue carried, so the joined one is ready the same way."""
    shared = frozenset.intersection(*(frozenset(member.issue.labels) for member in group))
    return sorted(shared - NOT_CARRIED)


def close_comment(joined: str) -> str:
    """The comment a replaced issue carries, naming the issue that took it in."""
    return f"Closed as joined into issue #{joined.removeprefix('GH-')}, which keeps every criterion."


def join_small_issues(
    issues: Sequence[JoinIssue], board: JoinBoard, emit: Emit, running: Collection[str] = ()
) -> list[str]:
    """File at most two joined issues and close the issues each replaces; return the numbers filed."""
    filed: list[str] = []
    for group in joins(issues, running)[:MAX_JOINS]:
        number = board.file_main_issue(
            title=joined_title(group), body=joined_body(group), labels=joined_labels(group)
        )
        for member in group:
            board.close_as_not_planned(member.issue.external_id, close_comment(number))
        replaced = [member.issue.external_id for member in group]
        emit("groom.issues_joined", {"issue": number, "replaced": replaced})
        filed.append(number)
    return filed
