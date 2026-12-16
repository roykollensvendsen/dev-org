"""The ``ready-check`` command: report why an issue is not ready to deliver."""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import TYPE_CHECKING

from dev_org.cli_shell import issue_arg, no_such_issue, unreachable
from dev_org.core import split as _split
from dev_org.core.board import (
    BoardIssue,
    dependency_states,
    priority_of,
    slice_reasons,
)
from dev_org.core.decisions_carried import decisions_reasons
from dev_org.core.delivery import DeliveryError
from dev_org.core.labels import NEEDS_SPLIT_LABEL
from dev_org.core.slice_parser import parse_issue

if TYPE_CHECKING:
    import argparse


def _gh() -> str:
    """The gh executable's absolute path (S607: no partial path)."""
    found = shutil.which("gh")
    if not found:
        message = "gh is not installed"
        raise DeliveryError(message)
    return found


def _open_numbers(gh: str, repo: str) -> list[dict[str, object]]:
    """Every open issue number on the board (for dependency resolution)."""
    probe = subprocess.run(  # noqa: S603 - gh with our own arguments
        [gh, "issue", "list", "-R", repo, "--state", "open", "--limit", "500", "--json", "number"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if probe.returncode != 0:
        return []
    parsed = json.loads(probe.stdout)
    if isinstance(parsed, list):
        return [item for item in parsed if isinstance(item, dict)]
    return []


def _read_one_issue(repo: str, number: str) -> BoardIssue | None:
    """One issue as the selector sees it (open or not), or None when unknown.

    Reads a single issue's labels, body, and state and resolves its declared
    ``## Depends on`` against the board, so ``ready-check`` and the loop judge
    readiness by exactly the same facts. None when the issue does not exist,
    so the caller can report that plainly.
    """
    gh = _gh()
    probe = subprocess.run(  # noqa: S603 - gh with our own arguments
        [gh, "issue", "view", number, "-R", repo, "--json", "number,title,labels,body,state"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if probe.returncode != 0:
        return None
    raw = json.loads(probe.stdout)
    open_numbers = frozenset(str(issue["number"]) for issue in _open_numbers(gh, repo))
    labels = frozenset(str(label["name"]) for label in (raw.get("labels") or []))
    body = str(raw.get("body") or "")
    return BoardIssue(
        external_id=str(raw.get("number") or number),
        title=str(raw.get("title") or number),
        labels=labels,
        has_open_pr=bool(
            subprocess.run(  # noqa: S603 - gh with our own arguments
                [
                    gh,
                    "pr",
                    "list",
                    "-R",
                    repo,
                    "--state",
                    "open",
                    "--head",
                    f"devorg-t-GH-{raw.get('number')}-fix",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            ).stdout.strip()
        ),
        body=body,
        # The same resolved ``## Depends on`` states the loop feeds its own
        # ``pick``, so an open dependency holds ready-check exactly when it
        # holds the loop (2026-12-09: only ``Blocked by`` was resolved, and
        # ready-check called an issue ``is ready`` whose ``## Depends on``
        # the loop was waiting on).
        dependencies=dependency_states(
            body,
            open_numbers=open_numbers,
            closed=_closed_issue_states(gh, repo, body, open_numbers=open_numbers),
        ),
    )


def _closed_issue_states(
    gh: str,
    repo: str,
    body: str,
    *,
    open_numbers: frozenset[str],
) -> dict[str, str]:
    """The closed state of a body's ``## Depends on`` numbers.

    Matches the loop's one read: a declared dependency found among the
    closed issues is ``completed`` unless it was closed as ``not_planned``
    (which ``slice_reasons`` then reports). A number the closed read cannot
    show is left out, and a failed read yields nothing, so
    ``dependency_states`` marks it ``unreadable`` and the issue waits for it
    as for an open one — never guessed done (issue #831).
    """
    depends_on = frozenset(str(number) for number in parse_issue(body).depends_on)
    needed = depends_on - open_numbers
    if not needed:
        return {}
    probe = subprocess.run(  # noqa: S603 - gh with our own arguments
        [
            gh,
            "issue",
            "list",
            "-R",
            repo,
            "--state",
            "closed",
            "--limit",
            "500",
            "--json",
            "number,stateReason",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if probe.returncode != 0:
        return {}
    states: dict[str, str] = {}
    for item in json.loads(probe.stdout):
        number = str(item.get("number"))
        if number in needed:
            reason = str(item.get("stateReason") or "").upper()
            states[number] = "not_planned" if reason == "NOT_PLANNED" else "completed"
    return states


def ready_check(args: argparse.Namespace) -> int:
    """Report why one issue is not ready, or confirm it is (t-GH-259, #335-AC3).

    ``dev-org ready-check <n>`` reads the issue and reports every gate it
    fails, using the loop's own verdict: the slice grammar of BOARD-R6
    (type and priority labels, the ``## Why``, acceptance criteria,
    expected files and ``## Depends on`` sections), the ``ready`` label,
    human/split holds, open dependencies, an open PR or branch. This is the
    same ``slice_reasons`` the loop's ``pick`` runs, so the operator's fresh
    view and the running process agree on what is eligible (2026-12-09:
    ready-check called bodies ``is ready`` that ``pick`` refused because
    they did not follow the grammar). ``--json`` emits the same report as
    JSON. It exits non-zero when the issue is not ready, so a scheduler or a
    human can act on the outcome. Reading is read-only: nothing here changes
    the board.
    """
    number = str(issue_arg(getattr(args, "issue", "") or None, command="ready-check"))
    repo = str(getattr(args, "repo", "roykollensvendsen/dev-org"))
    try:
        issue = _read_one_issue(repo, number)
    except DeliveryError as error:
        raise unreachable(
            "the board cannot be read",
            why=str(error),
            next_step=f"install gh, then: dev-org ready-check {number}",
        ) from error
    if issue is None:
        report = {"ready": False, "missing": ["no such issue"]}
        if getattr(args, "json", False):
            print(json.dumps(report))  # noqa: T201
            return 1
        raise no_such_issue(
            f"#{number} does not exist",
            why="GitHub knows no issue with that number",
            next_step="dev-org status",
        )
    peers = _read_peers(repo, number)
    missing = slice_reasons(issue, peers) + decisions_reasons(issue.body, peers)
    # An issue whose split proposal waits for the owner (BOARD-R9, BOARD-R28)
    # is reported with the command that answers it, so the operator knows what
    # to do from the reason alone (t-GH-790). Every other gate keeps its words.
    if NEEDS_SPLIT_LABEL in issue.labels:
        missing = [
            _split.waiting_for_split_reason(issue.external_id) if "split" in reason else reason
            for reason in missing
        ]
    ready = not missing
    report = {
        "external_id": issue.external_id,
        "priority": priority_of(issue),
        "ready": ready,
        "missing": missing,
    }
    if getattr(args, "json", False):
        print(json.dumps(report))  # noqa: T201
    else:
        prefix = "is ready" if ready else "is not ready:"
        priority_line = f" (priority {priority_of(issue)})"
        print(f"dev-org ready-check: #{issue.external_id}{priority_line} {prefix}")  # noqa: T201
        for reason in missing:
            print(f"  {reason}")  # noqa: T201
    return 0 if ready else 1


def _read_peers(repo: str, number: str) -> list[BoardIssue]:
    """Every other open issue as the selector sees it, for the grammar checks.

    The loop's slice grammar judges ``bad_epic``, ``bad_depends`` and
    ``circle`` from the board facts the open issues carry (which issue
    numbers exist, which are epics, and each issue's own dependencies), so
    ready-check needs the same board view the loop reads: labels, body, and
    resolved dependencies. The target issue itself is excluded; a peer that
    cannot be read is skipped, never guessed.
    """
    gh = _gh()
    probe = subprocess.run(  # noqa: S603 - gh with our own arguments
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
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if probe.returncode != 0:
        return []
    peers: list[BoardIssue] = []
    try:
        raw_issues = json.loads(probe.stdout)
    except ValueError:
        return []
    for raw in raw_issues:
        if str(raw.get("number")) == number:
            continue
        labels = frozenset(str(label["name"]) for label in (raw.get("labels") or []))
        body = str(raw.get("body") or "")
        peers.append(
            BoardIssue(
                external_id=str(raw.get("number")),
                title=str(raw.get("title") or ""),
                labels=labels,
                body=body,
            )
        )
    return peers
