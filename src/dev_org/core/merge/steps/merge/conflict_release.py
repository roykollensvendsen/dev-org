"""Release a PR in conflict that holds files a ready issue needs (issue #1411).

On 17 Dec PR #1353 sat in conflict with main all day. No step could take it,
yet it held the files of seven ready issues, so every lane stood idle. Now,
when the merge pass finds a PR in conflict that no step takes, it asks which
ready issues need that PR's files. When some do, the PR is released: its head
is kept under a ``partial/<issue>/<time>`` tag, the PR is closed, and its own
issue becomes eligible again. A PR in conflict that blocks no ready issue is
left as before.

The core asks the gateway only for named operations (``pr_files``,
``release_partial_pr``, ``add_issue_comment``) and never knows how they work.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.model.board.board_files import declared_files, files_overlap
from dev_org.model.names.branches import issue_number_from_branch
from dev_org.model.names.labels import READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from dev_org.core.merge.steps.merge import PullRequest
    from dev_org.model.board.board import BoardIssue

    #: Given a PR's issue and its files, the ready issues that need those files.
    Wanting = Callable[[str, frozenset[str]], list[str]]


def ready_wanting(issues: Iterable[BoardIssue]) -> Wanting:
    """Build the question "which ready issues need these files?" over a board."""
    board = list(issues)

    def wanting(holder: str, files: frozenset[str]) -> list[str]:
        return [
            issue.external_id
            for issue in board
            if issue.external_id != holder
            and READY_LABEL in issue.labels
            and files_overlap(declared_files(issue), files)
        ]

    return wanting


def release_if_blocking(
    gateway: object,
    pr: PullRequest,
    wanting: Wanting | None,
    record: Callable[[str, dict[str, object], str], None],
) -> str | None:
    """Release ``pr`` when a ready issue needs its files; return the tag, or None.

    None means the PR is left as today: no board to ask, no issue on its
    branch, no files readable, or no ready issue that needs them.
    """
    issue = issue_number_from_branch(pr.branch)
    files_of = getattr(gateway, "pr_files", None)
    release = getattr(gateway, "release_partial_pr", None)
    if wanting is None or issue is None or not callable(files_of) or not callable(release):
        return None
    freed = wanting(issue, frozenset(files_of(pr=pr.number)))
    if not freed:
        return None
    tag = str(release(pr=pr.number, branch=pr.branch, head_sha=pr.head_sha, issue=issue))
    names = ", ".join(f"issue #{number}" for number in freed)
    message = (
        f"PR #{pr.number} released: in conflict with main and no step could take it, "
        f"while it held files {names} need; work kept as tag {tag}, issue #{issue} eligible again"
    )
    payload: dict[str, object] = {"pr": pr.number, "issue": issue, "tag": tag, "frees": freed}
    record("merge.conflict_released", payload, message)
    comment = getattr(gateway, "add_issue_comment", None)
    if callable(comment):
        comment(pr.number, f"dev-org closed this pull request. {message}.")
    return tag
