"""Which issues the open pull requests hold, and their ready drafts.

Working out from the open pull requests which issues they hold (by the issue
their branch names, and by the closing keywords their body carries) keeps one
job apart from the board's selection (issue #4075): the board read and the
retry rules both ask this, and the board keeps its size under the limit.
``dev_org.model.board.board`` re-exports the four public names, so its callers do not
change.

The rules read a pull request as a plain mapping and take ``branch_issue`` as
an argument, so this module imports neither the board nor the gateway and the
modules form no import cycle.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from dev_org.model.contracts.delivery_error import DeliveryRefusedError
from dev_org.model.names.labels import ACCEPTED_LABEL, NEEDS_HUMAN_LABEL, PARTIAL_LABEL, READY_LABEL

if TYPE_CHECKING:
    import collections.abc


#: The logins dev-org's own GitHub App writes under: as a REST author, and
#: as ``gh issue list --json author`` names it.
DEVORG_LOGINS = frozenset({"dev-org-app[bot]", "app/dev-org-app", "dev-org-app"})

#: The two wait reasons of the guard on whose text reaches the engine (DEL-R39).
READY_BY_OTHER_REASON = "ready set by someone else"
EDITED_BY_OTHER_REASON = "edited by someone else"
#: The reason code a delivery refused, or a comment left out, by that guard is logged with.
UNTRUSTED_TEXT = "untrusted_text"

#: The skip reason of an issue from outside that the owner has not accepted.
INBOX_REASON = "waits for the owner in the inbox"

#: The skip reason of an accepted issue from outside whose body changed since (issue #5283).
EDITED_REASON = f"{INBOX_REASON}: edited after acceptance"


def from_outside(author: str, *, owner: str) -> bool:
    """Whether ``author`` is neither the owner nor dev-org; an unknown author ("") is trusted."""
    return bool(author) and author != owner and author not in DEVORG_LOGINS


def waits_in_inbox(author: str, labels: collections.abc.Iterable[str], *, owner: str) -> bool:
    """Whether an issue from outside still waits for the owner's acceptance.

    An issue written by neither the owner nor dev-org is not a task until
    the owner accepts it, by adding ``accepted`` (epic #4283, issue #4453).
    An unknown author ("") is the board's own copy or a local board, and
    is trusted as before.
    """
    if not from_outside(author, owner=owner):
        return False
    return ACCEPTED_LABEL not in set(labels)


def edited_after_acceptance(kept: str | None, now: str) -> bool:
    """Whether an accepted body's fingerprint ``now`` differs from the one ``kept`` at acceptance.

    No kept fingerprint means this is the first look since acceptance, so
    nothing has been edited yet (issue #5283).
    """
    return kept is not None and kept != now


class _InboxMark(Protocol):
    """Any board issue: only its inbox marks are read."""

    @property
    def in_inbox(self) -> bool: ...

    @property
    def edited_after_accept(self) -> bool: ...


def in_inbox(issue: _InboxMark) -> str | None:
    """The selection's gate: a stranger's issue waits until the owner accepts it, and again after an edit."""
    if not issue.in_inbox:
        return None
    return EDITED_REASON if issue.edited_after_accept else INBOX_REASON


#: The refusal's ``why:`` when GitHub did not say who added ``ready`` (issue #6594).
UNREADABLE_WHY = "the author of the ready label could not be read"


def untrusted_why(author: str | None, *, owner: str) -> str | None:
    """Why the ``ready`` label is not trusted, or ``None`` when the operator or dev-org added it."""
    if author is None:
        return UNREADABLE_WHY
    if author and (author == owner or author in DEVORG_LOGINS):
        return None
    return f"the ready label was last added by {author or 'a deleted account'}, not by {owner} or dev-org"


def refuse_untrusted_ready(
    issue: dict[str, object],
    external_id: str,
    *,
    ready_author: collections.abc.Callable[[str], str | None] | None,
    owner: str | None,
) -> None:
    """Raise a refusal coded ``untrusted_text`` when a stranger's ``ready`` would start the engine.

    The delivery's own last check of DEL-R39 (issue #6594), asked right before
    the engine runs, so a delivery started by hand or on a stale board read is
    refused too. The rule knows only a login: the caller passes a function that
    names who last added ``ready``, or ``None`` when that could not be read.
    A board without a reader (a local folder, a test) and an issue without
    ``ready`` (the operator's own ``dev-org deliver``) are left as before.
    """
    labels = issue.get("labels")
    if ready_author is None or not owner or not isinstance(labels, list) or READY_LABEL not in labels:
        return
    why = untrusted_why(ready_author(external_id), owner=owner)
    if why is None:
        return
    refusal = DeliveryRefusedError(
        error=f"{external_id} was not delivered: {UNTRUSTED_TEXT}",
        why=why,
        next=f"if the text is yours, remove ready and add it again as {owner}",
        external_id=external_id,
    )
    refusal.reason = UNTRUSTED_TEXT
    raise refusal


#: GitHub's closing keywords followed by a bare ``#N`` in the same
#: repository: "Closes #12", "fixes: #12", "Resolved #12". A bare mention
#: ("see #12", "Part of #12") does not match, so it never holds an issue.
_CLOSING_REFERENCE = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b:?\s+#(\d+)\b",
    re.IGNORECASE,
)


def closed_by_body(body: str) -> frozenset[str]:
    """The issue numbers a pull request body says it closes.

    Reads the closing keywords GitHub itself honours, each followed by a
    ``#N`` in the same repository. An issue merely mentioned is not counted.
    """
    return frozenset(_CLOSING_REFERENCE.findall(str(body or "")))


def issues_held_by_open_prs(
    prs: collections.abc.Iterable[collections.abc.Mapping[str, object]],
    *,
    branch_issue: collections.abc.Callable[[str], str],
) -> frozenset[str]:
    """Every issue number some open pull request holds, whatever its branch.

    An open pull request holds the issue its delivery branch names (read by
    ``branch_issue``, which returns "" for a branch that names none) and every
    issue its body says it closes. On
    15 December the loop looked only for its own branch, missed a rescue that
    closed the issue from another branch, and delivered it twice (issue #1011).
    """
    held: set[str] = set()
    for pr in prs:
        number = branch_issue(str(pr.get("headRefName") or ""))
        if number and not _kept_for_retry(pr):
            held.add(number)
        held |= closed_by_body(str(pr.get("body") or ""))
    return frozenset(held)


def issues_held_by_ready_prs(
    prs: collections.abc.Iterable[collections.abc.Mapping[str, object]],
    *,
    branch_issue: collections.abc.Callable[[str], str],
) -> frozenset[str]:
    """Every issue an open, non-draft pull request holds by branch or body (issue #1116)."""
    ready = [pr for pr in prs if not pr.get("isDraft")]
    return issues_held_by_open_prs(ready, branch_issue=branch_issue)


def prs_waiting_on_human(
    prs: collections.abc.Iterable[collections.abc.Mapping[str, object]],
    *,
    branch_issue: collections.abc.Callable[[str], str],
) -> dict[str, str]:
    """Issue number to the open pull request of it that carries ``needs:human`` (issue #6790).

    On 02.01 issue #6756 was delivered again while PR #6781 waited for the
    owner, because only the merge pass read that label.
    """
    waiting: dict[str, str] = {}
    for pr in prs:
        if NEEDS_HUMAN_LABEL not in _label_names(pr):
            continue
        numbers = {branch_issue(str(pr.get("headRefName") or ""))} | closed_by_body(str(pr.get("body") or ""))
        for number in numbers - {""}:
            waiting.setdefault(number, str(pr.get("number") or ""))
    return waiting


def _label_names(pr: collections.abc.Mapping[str, object]) -> set[str]:
    """The names of a pull request's labels, as objects or plain strings."""
    raw = pr.get("labels")
    items = raw if isinstance(raw, list) else []
    return {str(item.get("name")) if isinstance(item, dict) else str(item) for item in items}


def pr_claims(
    prs: collections.abc.Iterable[collections.abc.Mapping[str, object]],
    *,
    branch_issue: collections.abc.Callable[[str], str],
) -> tuple[frozenset[str], frozenset[str]]:
    """The issues held by any open pull request, and those held by a ready one."""
    listed = list(prs)
    return (
        issues_held_by_open_prs(listed, branch_issue=branch_issue),
        issues_held_by_ready_prs(listed, branch_issue=branch_issue),
    )


def _changed_paths(pr: collections.abc.Mapping[str, object]) -> frozenset[str]:
    """The paths GitHub lists under a pull request's ``files``, or none."""
    raw = pr.get("files")
    items = raw if isinstance(raw, list) else []
    return frozenset(str(item.get("path")) for item in items if isinstance(item, dict) and item.get("path"))


def files_of_open_prs(
    prs: collections.abc.Iterable[collections.abc.Mapping[str, object]],
    *,
    branch_issue: collections.abc.Callable[[str], str],
) -> dict[str, frozenset[str]]:
    """Issue number to the files its open pull requests changed, as GitHub reports them (issue #6101).

    An issue gets the files of the pull request on its branch and of every one whose body closes it,
    so a pull request a person's session opened holds its real files too.
    """
    files: dict[str, frozenset[str]] = {}
    for pr in prs:
        paths = _changed_paths(pr)
        numbers = {branch_issue(str(pr.get("headRefName") or ""))} | closed_by_body(str(pr.get("body") or ""))
        for number in numbers - {""}:
            files[number] = files.get(number, frozenset()) | paths
    return files


#: The start of every branch dev-org pushes; a branch without it is a person's (issue #6869).
DEVORG_BRANCH_PREFIX = "devorg/"


def branches_without_pr(
    branches: collections.abc.Iterable[str],
    prs: collections.abc.Iterable[collections.abc.Mapping[str, object]],
) -> list[str]:
    """dev-org's pushed branches that no open pull request comes from (issue #6869).

    A person's branch never holds anything, so a branch whose name does not
    start with ``devorg/`` is left out.
    """
    heads = {str(pr.get("headRefName") or "") for pr in prs}
    return [name for name in branches if name.startswith(DEVORG_BRANCH_PREFIX) and name not in heads]


def files_of_pushed_branches(
    branch_files: collections.abc.Mapping[str, frozenset[str]],
    *,
    branch_issue: collections.abc.Callable[[str], str],
) -> dict[str, tuple[str, frozenset[str]]]:
    """Issue number to the pushed branch that names it and the files that branch changed (issue #6869).

    BOARD-R16 and DEL-R15 let such a branch hold its files as an open pull
    request does. A branch that names no issue, or changed nothing, holds none.
    """
    held: dict[str, tuple[str, frozenset[str]]] = {}
    for name in sorted(branch_files):
        number = branch_issue(name) if name.startswith(DEVORG_BRANCH_PREFIX) else ""
        if number and branch_files[name]:
            held.setdefault(number, (name, frozenset(branch_files[name])))
    return held


def _kept_for_retry(pr: collections.abc.Mapping[str, object]) -> bool:
    """Whether an open draft waits for its issue's retry rather than holding it.

    A draft whose checks failed carries ``partial`` alone (no split or human
    wait) and stays open so the next attempt continues it (issue #942): its
    own issue stays pickable.
    """
    return bool(pr.get("isDraft")) and _label_names(pr) == {PARTIAL_LABEL}


# A dead hold: an open pull request or branch that serves a closed issue. The
# board audit reports it and the merge pass closes the drafts among it (issue
# #830), so the rule sits here below both (issue #6437).


@dataclass(frozen=True)
class OpenHold:
    """One open pull request (or branch) on the board, and the issue it serves.

    ``pr`` is the pull request's short identifier, or ``""`` for a branch with
    no pull request; ``branch`` is the delivery branch that carries the work;
    ``issue`` is the issue number the branch's name declares.
    """

    pr: str
    branch: str
    issue: str


@dataclass(frozen=True)
class AuditFinding:
    """One inconsistency the audit found, read-only.

    ``kind`` is one of the audit's kinds; ``issue`` is the board issue number it
    belongs to, or ``None`` when it is not issue-scoped. ``detail`` is why it
    fails. ``plan`` is what ``--repair`` would do — empty when the class needs
    a human decision. ``data`` holds the structured facts a repair needs (for
    a dead hold: the pull request and branch to close).
    """

    kind: str
    detail: str
    issue: str | None = None
    plan: str = ""
    data: collections.abc.Mapping[str, str] = field(default_factory=dict)


def dead_hold_findings(
    holds: list[OpenHold],
    closed: collections.abc.Collection[str],
) -> list[AuditFinding]:
    """An open PR or branch serving an issue that is no longer open.

    A delivery branch (``devorg/<n>-<slug>``, GIT-E8) declares the issue it
    serves; when that issue is closed the hold is dead — its work is either
    merged or abandoned, so nobody can touch the files it holds. The repair is
    mechanical and safe: close the pull request and delete the branch. The
    merge pass reads the same rule for its drafts (issue #830), so a draft on
    a closed issue is closed on the next pass, not only when an audit runs.
    """
    closed_numbers = set(closed)
    findings: list[AuditFinding] = []
    for hold in holds:
        if hold.issue not in closed_numbers:
            continue
        if hold.pr:
            what = f"open PR {hold.pr}"
            plan = f"close PR {hold.pr} and delete branch {hold.branch}"
        else:
            what = f"open branch {hold.branch}"
            plan = f"delete branch {hold.branch}"
        findings.append(
            AuditFinding(
                kind="dead_hold",
                issue=hold.issue,
                detail=f"{what} serves closed issue #{hold.issue}",
                plan=plan,
                data={"pr": hold.pr, "branch": hold.branch},
            )
        )
    return findings
