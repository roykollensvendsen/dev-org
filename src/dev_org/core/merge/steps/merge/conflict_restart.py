"""Start dev-org's own pull request again from main when no step solves its conflict (issue #4497).

When the conflict steps gave up, dev-org used to add ``needs:human`` and ask
the owner to rebase or close the pull request: 13 times from 11 to 25
December. The work can be made again on a new main, so now its branch is
kept under a tag, the pull request is closed with a comment naming the tag,
and its issue starts afresh from main, with the old work named on the issue.

A second lasting conflict on the same issue sets it aside with ``stopped``,
the way a stop that had its last round does (issue #4496). A person's pull
request is never closed here; it still waits for a person.

The core asks the gateway only for named operations (``release_partial_pr``,
``issue_comments``, ``read_issue``, ``add_issue_label``,
``add_issue_comment``) and never knows how they work (ADR-DEV-012).
"""

from __future__ import annotations

import contextlib
import hashlib
from typing import TYPE_CHECKING

from dev_org.model.names.branches import is_delivery_branch, issue_number_from_branch
from dev_org.model.names.labels import STOPPED_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.merge.steps.merge.model import PullRequest

    Record = Callable[[str, dict[str, object], str], None]

#: The hidden marker the restart leaves on the issue, so a second lasting conflict is known.
RESTART_MARKER = "<!-- dev-org:conflict-restart -->"
#: What a restart records on the trace.
RESTART_EVENT = "merge.conflict_restarted"
#: The diagnosis a set-aside for a lasting conflict names.
LASTING_CONFLICT = "lasting-conflict"
#: The event and marker of ``dev_org.core.set_aside`` (issue #4496), written here so
#: the merge module needs no new dependency; a test holds the two equal.
SET_ASIDE_EVENT = "backlog.set_aside"


def aside_marker(body: str) -> str:
    """The set-aside marker the groomer reads, with the digest of the issue body."""
    digest = hashlib.sha256(body.strip().encode("utf-8")).hexdigest()[:16]
    return f"<!-- dev-org:set-aside body={digest} waits= -->"


def restart_or_set_aside(gateway: object, pr: PullRequest, record: Record) -> str | None:
    """Close dev-org's own PR ``pr`` under a tag and start its issue again; the step's name.

    None means this rule does not take the PR: a person's branch, a branch
    that names no issue, or a gateway that cannot release a pull request.
    """
    issue = issue_number_from_branch(pr.branch)
    release = getattr(gateway, "release_partial_pr", None)
    if not is_delivery_branch(pr.branch) or issue is None or not callable(release):
        return None
    try:
        tag = str(release(pr=pr.number, branch=pr.branch, head_sha=pr.head_sha, issue=issue))
    except RuntimeError:  # a gateway with no release operation leaves the PR to the other steps
        return None
    again = RESTART_MARKER in "\n".join(_comments(gateway, issue))
    _comment(gateway, pr.number, pr_note(tag, issue, again=again))
    if again:
        return _set_aside(gateway, pr, issue, tag, record)
    _comment(gateway, f"GH-{issue}", restart_note(pr.number, tag))
    payload: dict[str, object] = {"pr": pr.number, "issue": issue, "tag": tag}
    record(RESTART_EVENT, payload, f"PR #{pr.number} closed as {tag}; issue #{issue} starts again from main")
    return f"closed as {tag}, issue #{issue} starts again from main"


def _set_aside(gateway: object, pr: PullRequest, issue: str, tag: str, record: Record) -> str:
    """Set issue ``issue`` aside with ``stopped`` after its second lasting conflict."""
    add = getattr(gateway, "add_issue_label", None)
    if callable(add):
        add(f"GH-{issue}", STOPPED_LABEL)
    note = (
        f"PR #{pr.number} conflicted with main again after a fresh start, so this issue is set aside "
        f"with `{STOPPED_LABEL}` for the daily report. The earlier work is kept as `{tag}`. "
        f"It comes back when its text changes, or when somebody removes `{STOPPED_LABEL}`."
    )
    _comment(gateway, f"GH-{issue}", f"{note}\n\n{aside_marker(_body(gateway, issue))}")
    payload: dict[str, object] = {"pr": pr.number, "issue": issue, "tag": tag, "cause": LASTING_CONFLICT}
    record(
        SET_ASIDE_EVENT,
        payload,
        f"issue #{issue} set aside: PR #{pr.number} conflicted again after a restart",
    )
    return f"closed as {tag}, issue #{issue} set aside as {STOPPED_LABEL}"


def pr_note(tag: str, issue: str, *, again: bool) -> str:
    """The comment that closes the pull request and names the tag its work is kept under."""
    after = (
        f"It is the second lasting conflict, so issue #{issue} is set aside with `{STOPPED_LABEL}`."
        if again
        else f"Issue #{issue} starts again from main."
    )
    return (
        "dev-org closed this pull request: it conflicts with main and no step could solve it. "
        f"The work is kept under the tag `{tag}`. {after}"
    )


def restart_note(pr: str, tag: str) -> str:
    """The comment on the issue that names the old work for the fresh attempt's brief."""
    return (
        f"PR #{pr} conflicted with main and no step could solve it, so it was closed. "
        f"This issue starts again from main. The old work is kept under the tag `{tag}`; "
        f"read it with `git show {tag}` and reuse what still fits.\n\n{RESTART_MARKER}"
    )


def _comments(gateway: object, issue: str) -> list[str]:
    """The issue's comment bodies, or none when they cannot be read."""
    read = getattr(gateway, "issue_comments", None)
    if not callable(read):
        return []
    try:
        return [str(body) for body in read(f"GH-{issue}")]
    except RuntimeError, OSError:  # GitHub out of reach: treat it as a first restart
        return []


def _body(gateway: object, issue: str) -> str:
    """The issue's body, so the set-aside can tell when its text changes; "" when unread."""
    read = getattr(gateway, "read_issue", None)
    if not callable(read):
        return ""
    with contextlib.suppress(Exception):
        found = read(f"GH-{issue}")
        return str(found.get("body") or "") if isinstance(found, dict) else ""
    return ""


def _comment(gateway: object, target: str, body: str) -> None:
    """Write one comment; a lost comment must not undo the close, the trace still tells."""
    comment = getattr(gateway, "add_issue_comment", None)
    if callable(comment):
        with contextlib.suppress(Exception):
            comment(target, body)
