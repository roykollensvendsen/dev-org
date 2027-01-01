"""The front door the commands reach the board through (issues #3509 and #3539).

The iteration, evidence-split and approve commands read milestones and
take the split and comment surfaces through it too, and ``dev-org issue
edit`` replaces an issue's body through it once the slice grammar passes
the new body (issue #5136).

A command may not import an adapter (epic #3322). This door takes the board
and the pull-request reader the caller chose (ADR-DEV-012) and returns the
facts ``dev-org show`` needs: one issue's row, every row for an epic's
children, and the issue's ``dev-org.pull-request.v1`` member of GIT-R26.
It knows only the contract of :class:`dev_org.model.contracts.adapter_contracts.board.BoardAdapter`.
"""

from __future__ import annotations

import contextlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from dev_org.core.board.issues.pull_request import (
    PullRequestGitHub,
    PullRequestRecord,
    merge_object,
    pull_request_object,
)
from dev_org.core.merge.gate.comments import CommentBoard
from dev_org.core.plan.slices.split import SplitBoard
from dev_org.model.slices.slice_faults import parse_body

if TYPE_CHECKING:
    from dev_org.model.contracts.adapter_contracts.board import BoardAdapter


class PullRequestReads(Protocol):
    """What the door reads of pull requests: one by number."""

    def read_pr(self, number: str) -> Mapping[str, object]:
        """The pull request's record as GitHub holds it."""
        ...


def issue_row(board: BoardAdapter, number: str) -> dict[str, object] | None:
    """The issue as the board holds it, or None when the board has no such issue."""
    try:
        return board.read_issue(number)
    except KeyError:
        return None


def board_rows(board: BoardAdapter) -> list[dict[str, object]]:
    """Every issue the board holds, or none when the board cannot be read."""
    # An epic without a readable board says so as null, whatever the failure.
    with contextlib.suppress(Exception):
        return board.fetch_changes()
    return []


def milestone_issues(board: BoardAdapter, title: str) -> list[dict[str, object]]:
    """Every issue of the milestone titled ``title`` (BOARD-R26), as ``dev-org iteration`` reads it.

    A board that reads milestones itself, as GitHub does, answers with open
    and closed issues; any other board answers from the rows it holds that
    carry the milestone, each with its ``number``.
    """
    read = getattr(board, "milestone_issues", None)
    if callable(read):
        return list(read(title))
    rows = board.fetch_changes()
    return [{**row, "number": row.get("external_id")} for row in rows if row.get("milestone") == title]


@dataclass(frozen=True)
class BodyEdit:
    """What replacing an issue's body came to: the grammar's faults, or the issue as it now stands."""

    faults: tuple[str, ...] = ()
    issue: dict[str, object] | None = None


def edit_body(board: BoardAdapter, number: str, body: str) -> BodyEdit:
    """Replace the issue's body through the board contract, unless the slice grammar faults it (BOARD-R4).

    A body with faults is refused and nothing is written; otherwise the board
    takes the new body and the issue is read back in its new state.
    """
    faults = tuple(fault.words for fault in parse_body(body).faults)
    if faults:
        return BodyEdit(faults=faults)
    board.update_issue(number, {"body": body})
    return BodyEdit(issue=board.read_issue(number))


TITLE_LIMIT = 60


def create_issue(board: object, title: str, body: str) -> BodyEdit:
    """Open one issue through the board contract, unless the title or the slice grammar faults it (BOARD-R4).

    Every fault is listed and nothing is opened; otherwise the new issue is
    read back with its number.
    """
    create = getattr(board, "create_issue", None)
    faults = (*_title_faults(title), *(fault.words for fault in parse_body(body).faults))
    if not callable(create):
        return BodyEdit(faults=(*faults, "this board cannot open issues"))
    if faults:
        return BodyEdit(faults=faults)
    number = str(create(title=title, body=body, labels=(), milestone=None)).lstrip("#")
    return BodyEdit(issue={"number": number, "title": title, "body": body, "state": "open"})


def _title_faults(title: str) -> tuple[str, ...]:
    """What is wrong with a new issue's title: empty, or over the limit."""
    if not title.strip():
        return ("the title is empty",)
    if len(title) > TITLE_LIMIT:
        return (f"the title is {len(title)} characters, over the limit of {TITLE_LIMIT}",)
    return ()


def split_board(board: object) -> SplitBoard | None:
    """The board, when it offers what carrying out a split writes; None otherwise."""
    return board if isinstance(board, SplitBoard) else None


def comment_board(board: object) -> CommentBoard | None:
    """The board, when it holds issue comments for a split note; None otherwise."""
    return board if isinstance(board, CommentBoard) else None


def pull_request_member(prs: PullRequestReads | None, issue: int) -> dict[str, object] | None:
    """The issue's ``dev-org.pull-request.v1`` object, or None when it has none.

    Only an issue with an open or merged pull request carries the member
    (GIT-R26); without a reader there is no member at all.
    """
    if prs is None:
        return None
    branch = _branch_for_issue(prs, issue)
    if not branch:
        return None
    pr_number = _pr_number_for_branch(prs, branch)
    if pr_number is None:
        return None
    return _from_record(prs.read_pr(pr_number), issue=issue, branch=branch, pr_number=pr_number)


def _openings(prs: object) -> dict[str, dict[str, object]]:
    """Every pull request the reader holds by number, when it can list them."""
    all_prs = getattr(prs, "_all_prs", None)
    return all_prs() if callable(all_prs) else {}


def _branch_for_issue(prs: object, issue: int) -> str | None:
    """The delivery branch for an issue: the first pull request's branch that names it.

    The branch is ``devorg/<issue>-<slug>``, and the slug is the title's
    words, which only the pull requests hold.
    """
    prefixes = (f"devorg/{issue}-", f"devorg-t-GH-{issue}-")
    for opening in _openings(prs).values():
        branch = str((opening or {}).get("headRefName") or "")
        if branch.startswith(prefixes):
            return branch
    return None


def _pr_number_for_branch(prs: object, branch: str) -> str | None:
    """The pull request number for a branch, whether open or merged (GIT-E16)."""
    for number, opening in _openings(prs).items():
        if str((opening or {}).get("headRefName") or "") == branch:
            return str(number)
    return None


def _from_record(
    record: Mapping[str, object], *, issue: int, branch: str, pr_number: str
) -> dict[str, object]:
    """One ``dev-org.pull-request.v1`` object from GitHub's pull-request record.

    ``draft``, ``labels`` and the merged state come from GitHub; a value only
    GitHub could report and the record does not hold reads ``null``.
    """
    record = record or {}
    merged = str(record.get("state") or "") == "MERGED"
    return pull_request_object(
        record=PullRequestRecord(
            number=pr_number,
            issue=issue,
            read_at=datetime.now(UTC).isoformat(),
            maker="dev-org",
            title=str(record.get("title") or ""),
            branch=branch,
            outcome="complete",
        ),
        github=PullRequestGitHub(
            status="ok",
            draft=bool(record.get("isDraft") or False),
            labels=_labels(record),
            merge=merge_object(
                state="merged" if merged else "waits_for_checks",
                at=None,
                by=None,
                method="rebase" if merged else None,
                rule=None,
                approved_by=None,
            ),
        ),
    )


def _labels(record: Mapping[str, object]) -> list[str] | None:
    """The pull request's label names as the record holds them, or None when it holds none."""
    raw_labels = record.get("labels")
    if not isinstance(raw_labels, list):
        return None
    return [str(label.get("name") or label) for label in raw_labels if isinstance(label, Mapping)]
