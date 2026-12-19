"""The loop's reads of the board: open issues, pull requests and dependency states.

Moved out of ``dev_org.service`` unchanged (slice S6 of the module map, issue
#1779). The service imports every name back under its old name, so the
commands and the tests that patch ``service._fetch_open_issues`` keep working.
"""

from __future__ import annotations

import json
import shutil
from typing import TYPE_CHECKING, Any, Protocol

from dev_org.core.board import BoardIssue, dependency_states, pr_claims
from dev_org.core.labels import ensure as ensure_labels
from dev_org.core.slice_parser import parse_issue
from dev_org.gateway import dependency_reads
from dev_org.gateway.local import LocalBoard, LocalBoardAdapter

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Sequence


class GhRun(Protocol):
    """Runs one ``gh`` command for a repository; the caller picks how it is signed in."""

    def __call__(self, command: Sequence[str], *, repo: str) -> subprocess.CompletedProcess[str]:
        """The finished ``gh`` process, whatever its exit code."""
        ...


class BoardReadError(RuntimeError):
    """A board read stopped: gh is missing or the board could not be read.

    The gateway sits below the delivery's core, so it raises its own error;
    the service turns it back into the delivery's error its callers catch.
    """


def _gh() -> str:
    """The gh executable's absolute path (S607: no partial path)."""
    found = shutil.which("gh")
    if not found:
        message = "gh is not installed"
        raise BoardReadError(message)
    return found


def _branch_issue_number(branch: str) -> str:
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


def _ensure_loop_labels(repo: str, *, run: GhRun) -> tuple[str, ...]:
    """Create the BOARD-R9 labels a loop start finds missing, never an area: one.

    The loop knows exactly the table's labels. An existing label keeps its
    colour and description; a missing one is created with the description
    the table gives. Best effort: an unreadable or unwritable board leaves
    the loop to run as before, since labels only steer the pick.
    """
    if repo.startswith("local:"):
        return ()
    gh = _gh()
    probe = run([gh, "label", "list", "-R", repo, "--limit", "200", "--json", "name"], repo=repo)
    if probe.returncode != 0:
        return ()
    try:
        listed = json.loads(probe.stdout)
    except ValueError:
        return ()
    existing = {str(item.get("name")) for item in listed if isinstance(item, dict) and item.get("name")}

    def create(name: str, description: str) -> None:
        run([gh, "label", "create", name, "-R", repo, "--description", description], repo=repo)

    return ensure_labels(existing, create)


def _fetch_open_issues(repo: str, *, run: GhRun) -> list[BoardIssue]:
    """Open issues as the selector sees them, from the authenticated board.

    ``repo`` is either a GitHub ``owner/name`` or ``local:<directory>`` for
    the file-based board adapter (issue #335 AC4): a local board lets a
    developer exercise the selection and the loop end-to-end without a live
    board or GitHub token, which is what the synthetic-board acceptance case
    A87 demands. A PR for the same branch counts as already in flight, so
    the loop does not start a second delivery for it.
    """
    if repo.startswith("local:"):
        return _fetch_local_issues(repo.removeprefix("local:"))
    gh = _gh()
    # --limit 500: gh defaults to the 30 newest open issues, so with more
    # than 30 open issues the oldest (the highest-priority, created first)
    # are invisible to the loop (HANDOVER §0.3, issue #254). The call runs as
    # the app, so a hub with no gh login reads the board too (issue #1335).
    probe = run(
        [
            gh,
            "issue",
            "list",
            "-R",
            repo,
            "--state",
            "open",
            "--limit",
            "500",
            "--json",
            "number,title,labels,body",
        ],
        repo=repo,
    )
    if probe.returncode != 0:
        message = f"dev-org work: cannot read the board: {probe.stderr.strip()[-200:]}"
        raise BoardReadError(message)
    issues = json.loads(probe.stdout)
    open_numbers = {str(issue["number"]) for issue in issues}
    parsed = {str(issue["number"]): parse_issue(str(issue.get("body") or "")) for issue in issues}
    needed = {str(number) for form in parsed.values() for number in form.depends_on}
    closed = _closed_dependency_states(gh, repo, needed - open_numbers, run=run)
    held_by_prs, ready_by_prs = pr_claims(_open_prs(gh, repo, run=run), branch_issue=_branch_issue_number)
    return [_board_issue(issue, open_numbers, closed, (held_by_prs, ready_by_prs)) for issue in issues]


def _board_issue(
    issue: dict[str, Any],
    open_numbers: set[str],
    closed: dict[str, str],
    claims: tuple[frozenset[str], frozenset[str]],
) -> BoardIssue:
    """One open issue of the GitHub read, with its pull request claims and dependency states."""
    held_by_prs, ready_by_prs = claims
    number = str(issue["number"])
    labels = frozenset(str(label["name"]) for label in (issue.get("labels") or []))
    body = str(issue.get("body") or "")
    dependencies = dependency_states(
        body,
        open_numbers=open_numbers,
        closed=closed,
    )
    return BoardIssue(
        external_id=number,
        title=str(issue["title"]),
        labels=labels,
        has_open_pr=number in held_by_prs,
        has_ready_pr=number in ready_by_prs,
        body=body,
        dependencies=dependencies,
    )


def _open_prs(gh: str, repo: str, *, run: GhRun) -> list[dict[str, object]]:
    """Every open pull request on the board, with branch and body, in one read.

    Feeds the per-issue ``has_open_pr`` flag of ``_fetch_open_issues``: an
    issue is held by the open pull request on its own delivery branch and by
    any open pull request whose body says it closes the issue (issue #1011).
    One call replaces the per-issue ``gh pr list --head`` N+1 (issue #527). Best
    effort: a failed read or unparsable answer yields no pull requests, so
    the flag reads false and the command the board backs never crashes.
    """
    probe = run(
        [
            gh,
            "pr",
            "list",
            "-R",
            repo,
            "--state",
            "open",
            "--limit",
            "500",
            "--json",
            "number,headRefName,body,isDraft,labels",
        ],
        repo=repo,
    )
    if probe.returncode != 0:
        return []
    try:
        prs = json.loads(probe.stdout)
    except json.JSONDecodeError:
        return []
    if not isinstance(prs, list):
        return []
    return [pr for pr in prs if isinstance(pr, dict)]


def _closed_dependency_states(gh: str, repo: str, numbers: set[str], *, run: GhRun) -> dict[str, str]:
    """The state of each dependency off the open board: a closed issue or a pull request.

    A dependency no read can show is left out, and ``dependency_states``
    marks it unreadable, which waits (issue #831, issue #1472).
    """
    return dependency_reads.closed_dependency_states(gh, repo, numbers, run=run)


def _fetch_local_issues(directory: str) -> list[BoardIssue]:
    """Open issues from the file-based local board adapter (issue #335 AC4).

    Reads every issue file the ``LocalBoard`` stores (one JSON file per
    issue, skip the ``Done`` ones), in the same shape the GitHub path
    produces: labels, body, open PR and resolved dependencies. A local
    board has no PR state, so ``has_open_pr`` stays false and a ``## Depends
    on`` reference counts only while the referenced issue is also on the
    board — matching the open-set resolution of the GitHub path.
    """
    board = LocalBoardAdapter(board=LocalBoard(directory))
    open_issues = board.fetch_changes()
    open_numbers = {str(issue["external_id"]) for issue in open_issues}
    result: list[BoardIssue] = []
    for raw in open_issues:
        external_id = str(raw["external_id"])
        raw_labels = raw.get("labels")
        labels_values = raw_labels if isinstance(raw_labels, list) else []
        labels = frozenset(str(label) for label in labels_values)
        body = str(raw.get("body") or "")
        dependencies = {
            str(dep): ("open" if str(dep) in open_numbers else "completed")
            for dep in parse_issue(body).depends_on
        }
        result.append(
            BoardIssue(
                external_id=external_id,
                title=str(raw.get("title") or external_id),
                labels=labels,
                body=body,
                dependencies=dependencies,
            )
        )
    return result


__all__ = [
    "BoardReadError",
    "GhRun",
    "_branch_issue_number",
    "_closed_dependency_states",
    "_ensure_loop_labels",
    "_fetch_local_issues",
    "_fetch_open_issues",
    "_gh",
    "_open_prs",
]
