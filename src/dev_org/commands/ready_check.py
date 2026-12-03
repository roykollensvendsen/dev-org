"""The ``ready-check`` command: report why an issue is not ready to deliver."""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import TYPE_CHECKING

from dev_org.core.board import BoardIssue, parse_blocked_by, ready_reasons
from dev_org.core.delivery import DeliveryError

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
    ``Blocked by`` dependencies against the open set, so ``ready-check`` and
    the loop judge readiness by exactly the same facts. None when the issue
    does not exist, so the caller can report that plainly.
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
        blocked_by=parse_blocked_by(body) & open_numbers,
    )


def ready_check(args: argparse.Namespace) -> int:
    """Report whether one issue is ready for the loop to pick (t-GH-259).

    ``dev-org ready-check <n>`` reads the issue and prints every readiness
    gate it fails — the ``ready`` label, any open ``Blocked by`` dependency,
    and the body's "Expected files" list — and exits non-zero when it is not
    ready, so a scheduler or a human can act on the outcome. ``--json`` emits
    the same report as JSON. Reading is read-only: nothing here changes the
    board.
    """
    number = str(getattr(args, "issue", "") or "")
    repo = str(getattr(args, "repo", "roykollensvendsen/dev-org"))
    if not number:
        print("dev-org ready-check: a starting issue number is required.")  # noqa: T201
        return 2
    try:
        issue = _read_one_issue(repo, number)
    except DeliveryError as error:
        print(f"dev-org ready-check: {error}")  # noqa: T201
        return 1
    if issue is None:
        report = {"ready": False, "missing": ["no such issue"]}
        if getattr(args, "json", False):
            print(json.dumps(report))  # noqa: T201
        else:
            print(f"dev-org ready-check: #{number} is not ready: no such issue")  # noqa: T201
        return 1
    missing = ready_reasons(issue)
    if issue.has_open_pr:
        missing.append("it already has an open PR")
    if "type:epic" in issue.labels:
        missing.append("it is an epic, not a delivery")
    ready = not missing
    report = {"external_id": issue.external_id, "ready": ready, "missing": missing}
    if getattr(args, "json", False):
        print(json.dumps(report))  # noqa: T201
    else:
        prefix = "is ready" if ready else "is not ready:"
        print(f"dev-org ready-check: #{issue.external_id} {prefix}")  # noqa: T201
        for reason in missing:
            print(f"  {reason}")  # noqa: T201
    return 0 if ready else 1
