"""The loop's board reads: what is open on the board right now (issue #1867).

Moved out of ``dev_org.service`` without a change in behaviour; the service
keeps its old names as aliases until its callers move here (slice S6 of
docs/design/module-map.md).
"""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from dev_org.backlog import archive
from dev_org.core.board import BoardIssue, dependency_states
from dev_org.core.board_holds import pr_claims, waits_in_inbox
from dev_org.core.delivery_error import DeliveryError
from dev_org.core.labels import ensure as ensure_labels
from dev_org.core.slice_parser import parse_issue
from dev_org.gateway.board_read.expert_reads import expert_lines
from dev_org.gateway.board_read.kept_copy import (
    journal_read_from_copy,
    read_copy,
)
from dev_org.gateway.board_read.kept_copy import (
    keep as keep_copy,
)
from dev_org.gateway.dependency_reads import closed_dependency_states as read_closed_dependency_states
from dev_org.gateway.local import LocalBoard, LocalBoardAdapter

if TYPE_CHECKING:
    from collections.abc import Callable

    # Each read takes ``run``, the caller's way to run ``gh`` with a token
    # (the token helper's ``run_gh`` in the service), so the gateway never
    # imports the token helper that itself imports the gateway (issue #1659).
    from dev_org.core.adapter_contracts.gateway import GhRunner


#: The most open issues one read returns; a read this long may lack some.
READ_LIMIT = 500


class CompleteRead(list[BoardIssue]):
    """The open issues of one live read known to hold every one of them (issue #4615).

    Only such a read shows that a missing issue has closed. A read from the
    kept copy, or one that may have been cut short, is a plain list.
    """


class OpenNumbers:
    """The open issue numbers of the look's own board read, when that read was complete (issue #4615).

    The loop's later steps may hold issues back from the look, as a red main
    does, so an issue missing there has not closed. This notes the numbers
    before any step does so.
    """

    def __init__(self) -> None:
        """Start with no numbers, which closes nothing, until a complete read is noted."""
        self._numbers: frozenset[int] = frozenset()

    def noting(self, fetch: Callable[[], list[BoardIssue]]) -> Callable[[], list[BoardIssue]]:
        """The same board read, with the numbers of each complete read noted."""

        def _fetch() -> list[BoardIssue]:
            self._numbers = frozenset()
            issues = fetch()
            if isinstance(issues, CompleteRead):
                self._numbers = frozenset(int(issue.external_id) for issue in issues)
            return issues

        return _fetch

    def __call__(self) -> frozenset[int]:
        """The numbers of the latest read; empty when it was not complete."""
        return self._numbers


def gh() -> str:
    """The gh executable's absolute path (S607: no partial path)."""
    found = shutil.which("gh")
    if not found:
        message = "gh is not installed"
        raise DeliveryError(message)
    return found


def ensure_loop_labels(repo: str, *, run: GhRunner) -> tuple[str, ...]:
    """Create the BOARD-R9 labels a loop start finds missing, never an area: one.

    The loop knows exactly the table's labels. An existing label keeps its
    colour and description; a missing one is created with the description
    the table gives. Best effort: an unreadable or unwritable board leaves
    the loop to run as before, since labels only steer the pick.
    """
    if repo.startswith("local:"):
        return ()
    gh_path = gh()
    probe = run([gh_path, "label", "list", "-R", repo, "--limit", "200", "--json", "name"], repo=repo)
    if probe.returncode != 0:
        return ()
    try:
        listed = json.loads(probe.stdout)
    except ValueError:
        return ()
    existing = {str(item.get("name")) for item in listed if isinstance(item, dict) and item.get("name")}

    def create(name: str, description: str) -> None:
        run([gh_path, "label", "create", name, "-R", repo, "--description", description], repo=repo)

    return ensure_labels(existing, create)


def branch_issue_number(branch: str) -> str:
    """The bare issue number a delivery branch names, or "" when it names none.

    Reads ``devorg/<n>-<slug>`` and the generation-1 ``devorg-t-GH-<n>-fix``
    form alike, so the board can tell whether an issue already has an open PR
    whichever of dev-org's own branch shapes carries it. A person's branch, or
    a branch that is not dev-org's, yields "" so it never claims an issue.
    """
    text = str(branch or "")
    if text.startswith("devorg-t-GH-"):
        return text[len("devorg-t-GH-") :].split("-", 1)[0]
    if text.startswith("devorg/"):
        return text[len("devorg/") :].split("-", 1)[0]
    return ""


def fetch_open_issues(repo: str, *, run: GhRunner) -> list[BoardIssue]:
    """Open issues as the selector sees them, from the authenticated board.

    ``repo`` is either a GitHub ``owner/name`` or ``local:<directory>`` for
    the file-based board adapter (issue #335 AC4): a local board lets a
    developer exercise the selection and the loop end-to-end without a live
    board or GitHub token, which is what the synthetic-board acceptance case
    A87 demands. A PR for the same branch counts as already in flight, so
    the loop does not start a second delivery for it.

    A good GitHub read is kept in the state folder (epic #4283). When the
    read fails, a fresh kept copy is read instead and the loop picks from
    it, journaling ``board.read_from_copy`` with the copy's age; a copy
    older than the named limit, or no copy at all, raises as it does today,
    so the loop waits rather than choosing stale work. Only a live read that
    surely holds every open issue is a ``CompleteRead`` (issue #4615).
    """
    if repo.startswith("local:"):
        return fetch_local_issues(repo.removeprefix("local:"))
    try:
        issues = _fetch_github_issues(repo, run=run)
    except DeliveryError:
        copy = read_copy()
        if copy is None:
            raise
        issues, age = copy
        journal_read_from_copy(age_s=age)
        return issues
    keep_copy(issues)
    keep_closed(gh(), repo, run=run)
    return issues


#: How many of the newest closed issues, and of the newest closed pull requests, one look keeps.
CLOSED_LIMIT = 100
#: The fields each closed read asks for, so a kept entry holds the whole issue.
_ISSUE_FIELDS = "number,title,body,labels,state,stateReason,closedAt"
_PR_FIELDS = "number,title,body,labels,state,closedAt"


def keep_closed(gh_path: str, repo: str, *, run: GhRunner) -> list[int]:
    """Keep the newest closed issues and pull requests in the backlog records (issue #4681).

    Each number is kept once, the first look that sees it closed. Best effort:
    a failed read keeps nothing, and the look goes on as before.
    """
    entries = [
        *_closed_read(gh_path, repo, "issue", _ISSUE_FIELDS, run=run),
        *_closed_read(gh_path, repo, "pr", _PR_FIELDS, run=run),
    ]
    return archive.keep(entries)


def _closed_read(gh_path: str, repo: str, noun: str, fields: str, *, run: GhRunner) -> list[dict[str, Any]]:
    """One ``gh <noun> list --state closed`` read, as entries the records keep; none when it fails."""
    command = [gh_path, noun, "list", "-R", repo, "--state", "closed", "--limit", str(CLOSED_LIMIT)]
    probe = run([*command, "--json", fields], repo=repo)
    try:
        listed = json.loads(probe.stdout) if probe.returncode == 0 else []
    except ValueError:
        return []
    kind = "pull_request" if noun == "pr" else "issue"
    return [_closed_entry(item, kind) for item in listed if _is_closed(item)]


def _is_closed(item: object) -> bool:
    """Whether one item of the answer is a numbered issue or pull request that GitHub says closed."""
    if not isinstance(item, dict) or "number" not in item:
        return False
    return str(item.get("state") or "").upper() in {"CLOSED", "MERGED"}


def _closed_entry(item: dict[str, Any], kind: str) -> dict[str, Any]:
    """One closed issue or pull request from GitHub's answer, in the records' shape."""
    labels = [label.get("name") for label in item.get("labels") or [] if isinstance(label, dict)]
    return {
        "number": item["number"],
        "kind": kind,
        "title": item.get("title") or "",
        "body": item.get("body") or "",
        "labels": labels,
        "state": item.get("state") or "",
        "state_reason": item.get("stateReason") or "",
        "closed_at": item.get("closedAt") or "",
    }


def look_up(number: int) -> dict[str, Any]:
    """A closed issue or pull request from the backlog records, never from GitHub (issue #4681).

    Raises :class:`dev_org.backlog.archive.NotKeptError` for a number never
    kept, so an unknown number is never read as open.
    """
    return archive.find(number)


def _fetch_github_issues(repo: str, *, run: GhRunner) -> list[BoardIssue]:
    """One live read of the open issues from the authenticated GitHub board."""
    gh_path = gh()
    # READ_LIMIT: gh defaults to the 30 newest open issues, so with more
    # than 30 open issues the oldest (the highest-priority, created first)
    # are invisible to the loop (HANDOVER §0.3, issue #254). The call runs as
    # the app, so a hub with no gh login reads the board too (issue #1335).
    command = [gh_path, "issue", "list", "-R", repo, "--state", "open", "--limit", str(READ_LIMIT)]
    probe = run([*command, "--json", "number,title,labels,body,author"], repo=repo)
    if probe.returncode != 0:
        message = f"dev-org work: cannot read the board: {probe.stderr.strip()[-200:]}"
        raise DeliveryError(message)
    issues = json.loads(probe.stdout)
    open_numbers = {str(issue["number"]) for issue in issues}
    parsed = {str(issue["number"]): parse_issue(str(issue.get("body") or "")) for issue in issues}
    needed = {str(number) for form in parsed.values() for number in form.depends_on}
    closed = closed_dependency_states(gh_path, repo, needed - open_numbers, run=run)
    held, ready = pr_claims(open_prs(gh_path, repo, run=run), branch_issue=branch_issue_number)
    board = [_board_issue(issue, held, ready, open_numbers, closed) for issue in issues]
    owner = repo.split("/", maxsplit=1)[0]
    board = [_with_inbox(issue, raw, owner=owner) for issue, raw in zip(board, issues, strict=True)]
    read = [replace(issue, expert_lines=expert_lines(gh_path, repo, issue.body, run=run)) for issue in board]
    return _marked(read)


def _marked(read: list[BoardIssue]) -> list[BoardIssue]:
    """A live read, marked as complete unless it is empty or may have been cut short."""
    return CompleteRead(read) if 0 < len(read) < READ_LIMIT else read


def _board_issue(
    issue: dict[str, Any],
    held: frozenset[str],
    ready: frozenset[str],
    open_numbers: set[str],
    closed: dict[str, str],
) -> BoardIssue:
    """One issue of the GitHub board's answer as the selector sees it."""
    number = str(issue["number"])
    body = str(issue.get("body") or "")
    return BoardIssue(
        external_id=number,
        title=str(issue["title"]),
        labels=frozenset(str(label["name"]) for label in (issue.get("labels") or [])),
        has_open_pr=number in held,
        has_ready_pr=number in ready,
        body=body,
        dependencies=dependency_states(body, open_numbers=open_numbers, closed=closed),
    )


def _with_inbox(issue: BoardIssue, raw: dict[str, Any], *, owner: str) -> BoardIssue:
    """The issue, marked as waiting in the inbox when a stranger wrote it (issue #4453)."""
    author = raw.get("author")
    login = str(author.get("login") or "") if isinstance(author, dict) else ""
    return replace(issue, in_inbox=waits_in_inbox(login, issue.labels, owner=owner))


def open_prs(gh_path: str, repo: str, *, run: GhRunner) -> list[dict[str, object]]:
    """Every open pull request on the board, with branch and body, in one read.

    Feeds the per-issue ``has_open_pr`` flag of ``fetch_open_issues``: an
    issue is held by the open pull request on its own delivery branch and by
    any open pull request whose body says it closes the issue (issue #1011).
    One call replaces the per-issue ``gh pr list --head`` N+1 (issue #527). Best
    effort: a failed read or unparsable answer yields no pull requests, so
    the flag reads false and the command the board backs never crashes.
    """
    command = [gh_path, "pr", "list", "-R", repo, "--state", "open", "--limit", "500"]
    probe = run([*command, "--json", "number,headRefName,body,isDraft,labels"], repo=repo)
    if probe.returncode != 0:
        return []
    try:
        prs = json.loads(probe.stdout)
    except json.JSONDecodeError:
        return []
    if not isinstance(prs, list):
        return []
    return [pr for pr in prs if isinstance(pr, dict)]


def closed_dependency_states(gh_path: str, repo: str, numbers: set[str], *, run: GhRunner) -> dict[str, str]:
    """The state of each dependency off the open board: a closed issue or a pull request.

    A dependency no read can show is left out, and ``dependency_states``
    marks it unreadable, which waits (issue #831, issue #1472). A number the
    backlog records keep is answered from them, without GitHub (issue #4681).
    """
    kept = archive.board_states(numbers)
    return kept | read_closed_dependency_states(gh_path, repo, numbers - kept.keys(), run=run)


def fetch_local_issues(directory: str) -> list[BoardIssue]:
    """Open issues from the file-based local board adapter (issue #335 AC4).

    Reads every issue file the ``LocalBoard`` stores (one JSON file per
    issue, skip the ``Done`` ones), in the same shape the GitHub path
    produces: labels, body, open PR and resolved dependencies. A local
    board has no PR state, so ``has_open_pr`` stays false and a ``## Depends
    on`` reference counts only while the referenced issue is also on the
    board — matching the open-set resolution of the GitHub path.
    """
    open_issues = LocalBoardAdapter(board=local_board(directory)).fetch_changes()
    open_numbers = {str(issue["external_id"]) for issue in open_issues}
    result: list[BoardIssue] = []
    for raw in open_issues:
        external_id = str(raw["external_id"])
        raw_labels = raw.get("labels")
        labels_values = raw_labels if isinstance(raw_labels, list) else []
        body = str(raw.get("body") or "")
        dependencies = {
            str(dep): ("open" if str(dep) in open_numbers else "completed")
            for dep in parse_issue(body).depends_on
        }
        result.append(
            BoardIssue(
                external_id=external_id,
                title=str(raw.get("title") or external_id),
                labels=frozenset(str(label) for label in labels_values),
                body=body,
                dependencies=dependencies,
            )
        )
    return result


def local_board(directory: str) -> LocalBoard:
    """The LocalBoard store over a directory, created when missing."""
    return LocalBoard(directory)
