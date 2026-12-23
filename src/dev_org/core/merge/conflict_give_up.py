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
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.branches import issue_number_from_branch

if TYPE_CHECKING:
    from collections.abc import Callable, MutableMapping

    from dev_org.core.merge import PullRequest

    Record = Callable[[str, dict[str, object], str], None]

#: How many returns on one head the pass makes before it gives the PR up.
RETURN_LIMIT = 3
#: How long one delivery may take; a return counts again only once this has passed (issue #2088).
DELIVERY_LIMIT = timedelta(minutes=30)


def _parts(returns: Mapping[str, str], pr: PullRequest) -> tuple[int, datetime | None]:
    """The count on ``pr``'s current head and when it last counted (None for an older entry)."""
    head, _, rest = returns.get(pr.number, "").partition(":")
    count, _, at = rest.partition(":")
    if not pr.head_sha or head != pr.head_sha or not count.isdigit():
        return 0, None
    try:
        return int(count), datetime.fromisoformat(at) if at else None
    except ValueError:
        return int(count), None


def returns_on_head(returns: Mapping[str, str], pr: PullRequest) -> int:
    """How often ``pr`` went back for a conflict on its current head; 0 for a new head."""
    return _parts(returns, pr)[0]


def last_returned(returns: Mapping[str, str], pr: PullRequest) -> datetime | None:
    """When ``pr`` last went back for a conflict on its current head, or None (issue #3414)."""
    return _parts(returns, pr)[1]


def count_return(
    returns: MutableMapping[str, str],
    pr: PullRequest,
    now: datetime,
    delivered: datetime | None = None,
) -> bool:
    """Write down one more return of ``pr`` on its current head; whether it counted.

    On 20 December PR #2080 was given up after three returns in five minutes,
    one per main move, while its engine was never started (issue #2088). A
    return now counts only when none counted yet on this head, when the PR's
    issue was ``delivered`` again since the last counted one, or when
    :data:`DELIVERY_LIMIT` has passed since it.
    """
    if not pr.head_sha:
        return False
    count, last = _parts(returns, pr)
    tried = count == 0 or last is None or now - last >= DELIVERY_LIMIT
    if not tried and last is not None and (delivered is None or delivered <= last):
        return False
    returns[pr.number] = f"{pr.head_sha}:{count + 1}:{now.isoformat()}"
    return True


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
