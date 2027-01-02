"""Read the board state of ``## Depends on`` numbers that are not open issues.

A number under ``## Depends on`` may name a closed issue or a pull request.
All of them are asked together in one query (issue #6750). Only when that
query fails are the closed issues read in one list, which holds only the
newest 500, and each number that list does not show asked on its own,
first as an issue and then as a pull request (issue #2610). A merged pull request counts as
``completed``, an open one as ``open``, and one closed without merging as
``not_planned``. A number GitHub says is no pull request either is
``not_found``. A read that fails leaves the number out, so the caller marks
it ``unreadable`` and the issue waits (issue #831, issue #1472). A read that
runs past ``READ_TIMEOUT`` seconds fails the same way (issue #5135).

The caller hands in the ``gh`` runner, so the gateway never imports the
app's credentials and the two modules form no cycle (issue #1679).
"""

from __future__ import annotations

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

from dev_org.adapters.gateway.dependency_batch import batch_states

if TYPE_CHECKING:
    import collections.abc

    from dev_org.model.contracts.adapter_contracts.gateway import GhRunner

#: A pull request's state as GitHub reports it, and the board state it means.
PULL_REQUEST_STATES = {"MERGED": "completed", "OPEN": "open", "CLOSED": "not_planned"}

#: How long, in seconds, one issue or pull request read may take (DEL-R51).
READ_TIMEOUT = 30

#: How many numbers are asked of GitHub at the same time.
_READERS = 8

#: The words GitHub uses when a number is no pull request.
_NOT_A_PULL_REQUEST = "Could not resolve to a PullRequest"

#: The words, in lower case, GitHub uses when a number is no issue.
_NOT_AN_ISSUE = "could not resolve to an issue"


def closed_dependency_states(
    gh: str, repo: str, numbers: collections.abc.Set[str], *, run: GhRunner
) -> dict[str, str]:
    """The board state of each number that is not an open issue.

    One query asks for every number, in well under a second where the list
    of closed issues takes several (issue #6750). Only when it fails are
    they read the older way. A failed read of the closed issues yields
    nothing, so every number waits as unreadable rather than being guessed done.
    """
    if not numbers:
        return {}
    batch = batch_states(gh, repo, numbers, run=run)
    return _listed_states(gh, repo, numbers, run=run) if batch is None else batch


def _listed_states(gh: str, repo: str, numbers: collections.abc.Set[str], *, run: GhRunner) -> dict[str, str]:
    """The states the list of closed issues shows, then each number it leaves out on its own."""
    command = [gh, "issue", "list", "-R", repo, "--state", "closed", "--limit", "500"]
    probe = run([*command, "--json", "number,stateReason"], repo=repo)
    if probe.returncode != 0:
        return {}
    states: dict[str, str] = {}
    for item in json.loads(probe.stdout):
        number = str(item.get("number"))
        if number in numbers:
            states[number] = _closed_state(item)
    missing = sorted(numbers - states.keys())
    with ThreadPoolExecutor(max_workers=_READERS) as pool:
        found = pool.map(lambda number: _one_state(gh, repo, number, run=run), missing)
        states.update({number: state for number, state in zip(missing, found, strict=True) if state})
    return states


def _one_state(gh: str, repo: str, number: str, *, run: GhRunner) -> str | None:
    """The board state of one number: as an issue, else as a pull request."""
    state = issue_state(gh, repo, number, run=run)
    return pull_request_state(gh, repo, number, run=run) if state is None else state


def issue_state(gh: str, repo: str, number: str, *, run: GhRunner) -> str | None:
    """The board state of one issue, "" when unreadable, or None when it is no issue.

    ``gh issue view`` answers for a pull request too, and only the address
    tells the two apart. A pull request closed without merging would
    otherwise read as a completed issue.
    """
    fields = "state,stateReason,url"
    try:
        probe = run(
            [gh, "issue", "view", number, "-R", repo, "--json", fields], repo=repo, timeout=READ_TIMEOUT
        )
    except subprocess.TimeoutExpired:
        return ""
    if probe.returncode != 0:
        return None if _NOT_AN_ISSUE in str(probe.stderr or "").lower() else ""
    answer = _json_object(probe.stdout)
    return "" if answer is None else _issue_answer_state(answer)


def _issue_answer_state(answer: dict[str, Any]) -> str | None:
    """The board state ``gh issue view`` printed, "" when unclear, or None for a pull request."""
    if "/issues/" not in str(answer.get("url") or ""):
        return None
    state = str(answer.get("state") or "").upper()
    if state == "CLOSED":
        return _closed_state(answer)
    return "open" if state == "OPEN" else ""


def pull_request_state(gh: str, repo: str, number: str, *, run: GhRunner) -> str:
    """The board state of one pull request, ``not_found``, or "" when unreadable."""
    try:
        probe = run(
            [gh, "pr", "view", number, "-R", repo, "--json", "state"], repo=repo, timeout=READ_TIMEOUT
        )
    except subprocess.TimeoutExpired:
        return ""
    if probe.returncode != 0:
        return "not_found" if _NOT_A_PULL_REQUEST in str(probe.stderr or "") else ""
    answer = _json_object(probe.stdout)
    if answer is None:
        return ""
    return PULL_REQUEST_STATES.get(str(answer.get("state") or "").upper(), "")


def _closed_state(issue: dict[str, Any]) -> str:
    """The board state a closed issue's reason means."""
    reason = str(issue.get("stateReason") or "").upper()
    return "not_planned" if reason == "NOT_PLANNED" else "completed"


def _json_object(text: str) -> dict[str, Any] | None:
    """The JSON object ``gh`` printed, or None when it printed anything else."""
    try:
        answer = json.loads(text)
    except json.JSONDecodeError:
        return None
    return answer if isinstance(answer, dict) else None
