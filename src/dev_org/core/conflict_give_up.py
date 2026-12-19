"""Close a PR the merge pass keeps returning for the same conflict (issue #1956).

On 19 Dec the merge pass sent PR #1902 back to its engine for a conflict 208
times on the same head. Nobody acted, so the PR stayed in conflict and its
issue was never picked again. Now the pass counts each return per PR and
head. Once a PR has gone back three times with no new commit, the pass closes
it with a comment naming the conflicting files, keeps its work under a tag,
and lets its issue be picked again.

The core asks the gateway only for named operations (``pr_conflict`` or
``pr_files``, ``release_partial_pr``, ``add_issue_comment``) and never knows
how they work.
"""

from __future__ import annotations

import contextlib
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from dev_org.core.branches import issue_number_from_branch

if TYPE_CHECKING:
    from collections.abc import Callable, MutableMapping

    from dev_org.core.merge import PullRequest

    Record = Callable[[str, dict[str, object], str], None]

#: How many returns on one head the pass makes before it gives the PR up.
RETURN_LIMIT = 3


def returns_on_head(returns: Mapping[str, str], pr: PullRequest) -> int:
    """How often ``pr`` went back for a conflict on its current head; 0 for a new head."""
    head, _, count = returns.get(pr.number, "").rpartition(":")
    if not pr.head_sha or head != pr.head_sha or not count.isdigit():
        return 0
    return int(count)


def count_return(returns: MutableMapping[str, str], pr: PullRequest) -> None:
    """Write down one more return of ``pr`` on its current head."""
    if pr.head_sha:
        returns[pr.number] = f"{pr.head_sha}:{returns_on_head(returns, pr) + 1}"


def give_up_if_returned(
    returns: MutableMapping[str, str], gateway: object, pr: PullRequest, record: Record
) -> str | None:
    """Close ``pr`` when it was returned ``RETURN_LIMIT`` times on one head; return the tag.

    None means the PR is handed on as before: it has not been returned often
    enough, its branch names no issue, or the gateway cannot release it.
    """
    issue = issue_number_from_branch(pr.branch)
    release = getattr(gateway, "release_partial_pr", None)
    if returns_on_head(returns, pr) < RETURN_LIMIT or issue is None or not callable(release):
        return None
    files = conflicting_files(gateway, pr.number)
    tag = str(release(pr=pr.number, branch=pr.branch, head_sha=pr.head_sha, issue=issue))
    returns.pop(pr.number, None)
    names = ", ".join(files) or "files the gateway could not name"
    message = (
        f"PR #{pr.number} given up: returned for a conflict {RETURN_LIMIT} times on head "
        f"{pr.head_sha} with no new commit; conflicting files: {names}; work kept as tag {tag}, "
        f"issue #{issue} can be picked again"
    )
    payload: dict[str, object] = {
        "pr": pr.number,
        "head": pr.head_sha,
        "files": list(files),
        "issue": issue,
        "tag": tag,
    }
    record("merge.conflict_given_up", payload, message)
    comment = getattr(gateway, "add_issue_comment", None)
    if callable(comment):
        # A lost comment must not undo the close; the trace still names the files.
        with contextlib.suppress(Exception):
            comment(pr.number, f"dev-org closed this pull request. {message}.")
    return tag


def conflicting_files(gateway: object, pr: str) -> tuple[str, ...]:
    """The files of ``pr`` that conflict, or the files it changes when those cannot be read."""
    read_conflict = getattr(gateway, "pr_conflict", None)
    if callable(read_conflict):
        with contextlib.suppress(Exception):
            facts = read_conflict(pr=pr)
            listed = facts.get("conflicting") if isinstance(facts, Mapping) else None
            if isinstance(listed, Sequence) and not isinstance(listed, str) and listed:
                return tuple(str(path) for path in listed)
    files_of = getattr(gateway, "pr_files", None)
    if callable(files_of):
        with contextlib.suppress(Exception):
            return tuple(str(path) for path in files_of(pr=pr))
    return ()
