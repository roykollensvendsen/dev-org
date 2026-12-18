"""Read the board state of ``## Depends on`` numbers that are not open issues.

A number under ``## Depends on`` may name a closed issue or a pull request.
The closed issues are read in one list; a number that list does not show is
asked as a pull request, one by one. A merged pull request counts as
``completed``, an open one as ``open``, and one closed without merging as
``not_planned``. A number GitHub says is no pull request either is
``not_found``. A read that fails leaves the number out, so the caller marks
it ``unreadable`` and the issue waits (issue #831, issue #1472).

The caller hands in the ``gh`` runner, so the gateway never imports the
app's credentials and the two modules form no cycle (issue #1679).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import collections.abc
    import subprocess

    #: Runs one ``gh`` command for ``repo``, never raising on its exit code.
    GhRunner = collections.abc.Callable[..., subprocess.CompletedProcess[str]]

#: A pull request's state as GitHub reports it, and the board state it means.
PULL_REQUEST_STATES = {"MERGED": "completed", "OPEN": "open", "CLOSED": "not_planned"}

#: The words GitHub uses when a number is no pull request.
_NOT_A_PULL_REQUEST = "Could not resolve to a PullRequest"


def closed_dependency_states(
    gh: str, repo: str, numbers: collections.abc.Set[str], *, run: GhRunner
) -> dict[str, str]:
    """The board state of each number that is not an open issue.

    A failed read of the closed issues yields nothing, so every number waits
    as unreadable rather than being guessed done.
    """
    if not numbers:
        return {}
    command = [gh, "issue", "list", "-R", repo, "--state", "closed", "--limit", "500"]
    probe = run([*command, "--json", "number,stateReason"], repo=repo)
    if probe.returncode != 0:
        return {}
    states: dict[str, str] = {}
    for item in json.loads(probe.stdout):
        number = str(item.get("number"))
        if number in numbers:
            reason = str(item.get("stateReason") or "").upper()
            states[number] = "not_planned" if reason == "NOT_PLANNED" else "completed"
    for number in sorted(numbers - states.keys()):
        state = pull_request_state(gh, repo, number, run=run)
        if state:
            states[number] = state
    return states


def pull_request_state(gh: str, repo: str, number: str, *, run: GhRunner) -> str:
    """The board state of one pull request, ``not_found``, or "" when unreadable."""
    probe = run([gh, "pr", "view", number, "-R", repo, "--json", "state"], repo=repo)
    if probe.returncode != 0:
        return "not_found" if _NOT_A_PULL_REQUEST in str(probe.stderr or "") else ""
    try:
        answer = json.loads(probe.stdout)
    except json.JSONDecodeError:
        return ""
    if not isinstance(answer, dict):
        return ""
    return PULL_REQUEST_STATES.get(str(answer.get("state") or "").upper(), "")
