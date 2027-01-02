"""The loop's board reads: what is open on the board right now (issue #1867).

Moved out of ``dev_org.service.loop.service`` without a change in behaviour; the service
keeps its old names as aliases until its callers move here (slice S6 of
docs/design/module-map.md).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from dev_org.adapters.gateway.board_read.branch_reads import pushed_branch_files
from dev_org.adapters.gateway.board_read.closed_keep import keep_closed
from dev_org.adapters.gateway.board_read.expert_reads import expert_lines
from dev_org.adapters.gateway.board_read.inbox_keep import hold_edited, keep_inbox
from dev_org.adapters.gateway.board_read.kept_copy import (
    journal_read_from_copy,
    read_copy,
)
from dev_org.adapters.gateway.board_read.kept_copy import (
    keep as keep_copy,
)
from dev_org.adapters.gateway.board_read.read_backoff import new_cycle, paced
from dev_org.adapters.gateway.board_read.trust_reads import newest_ready_actor
from dev_org.adapters.gateway.board_read.trust_reads import with_trust as trust_facts
from dev_org.adapters.gateway.dependency_reads import (
    closed_dependency_states as read_closed_dependency_states,
)
from dev_org.adapters.gateway.local import LocalBoard, LocalBoardAdapter
from dev_org.model.board.board import BoardIssue, dependency_states
from dev_org.model.board.board_holds import (
    files_of_open_prs,
    files_of_pushed_branches,
    pr_claims,
    prs_waiting_on_human,
    waits_in_inbox,
)
from dev_org.model.contracts.delivery_error import GITHUB_UNREACHABLE, DeliveryError
from dev_org.model.names.branches import issue_number_from_branch
from dev_org.model.names.labels import ensure as ensure_labels
from dev_org.model.slices.slice_parser import parse_issue

if TYPE_CHECKING:
    from collections.abc import Callable

    # Each read takes ``run``, the caller's way to run ``gh`` with a token
    # (the token helper's ``run_gh`` in the service), so the gateway never
    # imports the token helper that itself imports the gateway (issue #1659).
    from dev_org.model.contracts.adapter_contracts.gateway import GhRunner


#: The most open issues one read returns; a read this long may lack some.
READ_LIMIT = 500

#: The loop calls this as each cycle begins, so the cycle's reads share one live read (issue #6873).
new_board_cycle = new_cycle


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
    """The bare issue number a dev-org branch names, or "" when it names none.

    The core's one branch reader decides (issue #5277), so a delivery, a
    generation-1 delivery and a flow diagnosis's fix all claim their issue. A
    person's branch yields "" so it never claims an issue.
    """
    return issue_number_from_branch(branch) or ""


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
    it, journaling ``board.read_from_copy`` with the copy's age and why the
    live read failed (issue #6845); a copy
    older than the named limit, or no copy at all, raises as it does today,
    so the loop waits rather than choosing stale work. Only a live read that
    surely holds every open issue is a ``CompleteRead`` (issue #4615).
    """
    if repo.startswith("local:"):
        return fetch_local_issues(repo.removeprefix("local:"))
    try:
        # Every step of one loop cycle shares one live read, and a rate limit waits (issue #6873).
        issues = paced(repo, run, lambda: _read_in_time(repo, run=run))
    except DeliveryError as error:
        copy = read_copy()
        if copy is None:
            raise
        issues, age = copy
        journal_read_from_copy(age_s=age, reason=error.reason or "", error=str(error))
        return issues
    keep_copy(issues)
    return issues


def _read_in_time(repo: str, *, run: GhRunner) -> list[BoardIssue]:
    """The live read; one that GitHub does not answer in time fails like any other read (DEL-R51)."""
    try:
        return _fetch_github_issues(repo, run=run)
    except subprocess.TimeoutExpired as error:
        message = f"dev-org work: cannot read the board: no answer from GitHub in {error.timeout:g} s"
        raise DeliveryError(message, reason=GITHUB_UNREACHABLE) from error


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
        raise DeliveryError(message, reason=GITHUB_UNREACHABLE)
    issues = json.loads(probe.stdout)
    open_numbers = {str(issue["number"]) for issue in issues}
    parsed = {str(issue["number"]): parse_issue(str(issue.get("body") or "")) for issue in issues}
    needed = {str(number) for form in parsed.values() for number in form.depends_on}
    closed = closed_dependency_states(gh_path, repo, needed - open_numbers, run=run)
    prs = open_prs(gh_path, repo, run=run)
    held, ready = pr_claims(prs, branch_issue=branch_issue_number)
    board = [_board_issue(issue, held, ready, open_numbers, closed) for issue in issues]
    board = _with_pr_files(board, files_of_open_prs(prs, branch_issue=branch_issue_number))
    board = _with_branch_files(board, _branch_holds(gh_path, repo, prs, open_numbers, run=run))
    board = _with_human_waits(board, prs_waiting_on_human(prs, branch_issue=branch_issue_number))
    owner = repo.split("/", maxsplit=1)[0]
    board = [_with_inbox(issue, raw, owner=owner) for issue, raw in zip(board, issues, strict=True)]
    keep_inbox(repo, board, issues)
    board = hold_edited(repo, board, issues)
    board = trust_facts(gh_path, repo, board, run=run)
    read = _marked([replace(i, expert_lines=expert_lines(gh_path, repo, i.body, run=run)) for i in board])
    _keep_closed(gh_path, repo, read, prs, run=run)
    return read


def _keep_closed(
    gh_path: str, repo: str, read: list[BoardIssue], prs: list[dict[str, object]], *, run: GhRunner
) -> None:
    """Keep the tasks closed since the last complete read in dev-org's records, best effort (issue #4681)."""
    if not isinstance(read, CompleteRead):
        return
    seen = [issue.external_id for issue in read] + [str(pr.get("number")) for pr in prs]
    try:
        keep_closed(gh_path, repo, {int(number) for number in seen if number.isdigit()}, run=run)
    except OSError:
        return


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


def _with_pr_files(board: list[BoardIssue], files: dict[str, frozenset[str]]) -> list[BoardIssue]:
    """Each issue with the files GitHub reports its open pull requests changed (issue #6101)."""
    return [replace(issue, pr_files=files.get(issue.external_id, frozenset())) for issue in board]


def _branch_holds(
    gh_path: str, repo: str, prs: list[dict[str, object]], open_numbers: set[str], *, run: GhRunner
) -> dict[str, tuple[str, frozenset[str]]]:
    """Each open issue's pushed ``devorg/`` branch with no open pull request, and its files (issue #6869)."""
    branches = pushed_branch_files(
        gh_path, repo, prs, wanted=lambda name: branch_issue_number(name) in open_numbers, run=run
    )
    return files_of_pushed_branches(branches, branch_issue=branch_issue_number)


def _with_branch_files(
    board: list[BoardIssue], held: dict[str, tuple[str, frozenset[str]]]
) -> list[BoardIssue]:
    """Each issue with the pushed branch that holds its files, if any (issue #6869)."""
    empty: tuple[str, frozenset[str]] = ("", frozenset())
    return [
        replace(
            issue,
            pushed_branch=held.get(issue.external_id, empty)[0],
            branch_files=held.get(issue.external_id, empty)[1],
        )
        for issue in board
    ]


def _with_human_waits(board: list[BoardIssue], waiting: dict[str, str]) -> list[BoardIssue]:
    """Each issue with its open pull request that waits with ``needs:human``, if any (issue #6790)."""
    return [replace(issue, human_wait_pr=waiting.get(issue.external_id, "")) for issue in board]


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
    probe = run([*command, "--json", "number,headRefName,body,isDraft,labels,files"], repo=repo)
    if probe.returncode != 0:
        return []
    try:
        prs = json.loads(probe.stdout)
    except json.JSONDecodeError:
        return []
    if not isinstance(prs, list):
        return []
    return [pr for pr in prs if isinstance(pr, dict)]


#: One issue's author and its newest label events, for ``ready_author``.
_READY_AUTHOR_FIELDS = (
    "author { login } timelineItems(last: 50, itemTypes: [LABELED_EVENT]) {"
    " nodes { __typename ... on LabeledEvent { createdAt actor { login } label { name } } } }"
)


def ready_author(gh_path: str, repo: str, external_id: str, *, run: GhRunner) -> str | None:
    """Who last added ``ready`` to one issue, read right before its delivery (DEL-R39, issue #6594).

    GitHub can lag with a new issue's label events (issue #5326), so an issue
    whose events show no ``ready`` yet is named by its own author, as the board
    read does. ``None`` means GitHub did not answer, and the delivery is refused.
    """
    owner, name = repo.split("/", maxsplit=1)
    number = int(external_id.removeprefix("GH-"))
    issue = f"issue(number: {number}) {{ {_READY_AUTHOR_FIELDS} }}"
    ask = f'query {{ repository(owner: "{owner}", name: "{name}") {{ {issue} }} }}'
    try:
        probe = run([gh_path, "api", "graphql", "-f", f"query={ask}"], repo=repo)
        answer = json.loads(probe.stdout) if probe.returncode == 0 else None
    except OSError, subprocess.SubprocessError, ValueError:
        return None
    return _ready_author_of(answer)


def _ready_author_of(answer: object) -> str | None:
    """The ``ready`` author in GitHub's answer, else the issue's author; None when neither is there."""
    data = answer.get("data") if isinstance(answer, dict) else None
    found = data.get("repository") if isinstance(data, dict) else None
    issue = found.get("issue") if isinstance(found, dict) else None
    if not isinstance(issue, dict):
        return None
    actor = newest_ready_actor(issue)
    if actor is not None:
        return actor
    author = issue.get("author")
    login = author.get("login") if isinstance(author, dict) else None
    return str(login) if login else None


def closed_dependency_states(gh_path: str, repo: str, numbers: set[str], *, run: GhRunner) -> dict[str, str]:
    """The state of each dependency off the open board: a closed issue or a pull request.

    A dependency no read can show is left out, and ``dependency_states``
    marks it unreadable, which waits (issue #831, issue #1472).
    """
    return read_closed_dependency_states(gh_path, repo, numbers, run=run)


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
