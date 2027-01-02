"""Read the state of many ``## Depends on`` numbers in one GitHub call.

Asking GitHub about each older dependency on its own took one call, about
a second, per number, and made most of ``dev-org status``'s wait (issue
#6750). One GraphQL query asks for up to ``BATCH`` numbers at once, each as
an issue or a pull request. A number GitHub cannot resolve is ``not_found``.
A batch whose answer cannot be read yields ``None``, so the caller falls back
to asking one number at a time.
"""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import collections.abc

    from dev_org.model.contracts.adapter_contracts.gateway import GhRunner

#: How many numbers one query asks for; GitHub limits a query's size.
BATCH = 100

#: How long, in seconds, one batch may take (DEL-R51).
READ_TIMEOUT = 30

#: A pull request's state as GitHub reports it, and the board state it means.
_PULL_REQUEST_STATES = {"MERGED": "completed", "OPEN": "open", "CLOSED": "not_planned"}

_FIELDS = "__typename ... on Issue { state stateReason } ... on PullRequest { state }"


def batch_states(
    gh: str, repo: str, numbers: collections.abc.Iterable[str], *, run: GhRunner
) -> dict[str, str] | None:
    """The board state of each number, or None when any batch could not be read."""
    wanted = sorted({number for number in numbers if number.isdigit()})
    states: dict[str, str] = {}
    for start in range(0, len(wanted), BATCH):
        found = _one_batch(gh, repo, wanted[start : start + BATCH], run=run)
        if found is None:
            return None
        states.update(found)
    return states


def _one_batch(gh: str, repo: str, numbers: list[str], *, run: GhRunner) -> dict[str, str] | None:
    """The states of one batch of numbers, or None when GitHub's answer holds no data."""
    try:
        probe = run(
            [gh, "api", "graphql", "-f", f"query={query(repo, numbers)}"], repo=repo, timeout=READ_TIMEOUT
        )
    except subprocess.TimeoutExpired:
        return None
    answer = _json(probe.stdout)
    nodes = _repository_nodes(answer)
    if nodes is None:
        return None
    missing = _not_found(answer)
    states = {
        number: "not_found" if f"n{number}" in missing else node_state(nodes.get(f"n{number}"))
        for number in numbers
    }
    return {number: state for number, state in states.items() if state}


def query(repo: str, numbers: list[str]) -> str:
    """The GraphQL query that asks for every number of one batch by its own alias."""
    owner, _, name = repo.partition("/")
    asks = " ".join(f"n{number}: issueOrPullRequest(number: {number}) {{ {_FIELDS} }}" for number in numbers)
    return f'query {{ repository(owner: "{owner}", name: "{name}") {{ {asks} }} }}'


def _json(text: str) -> dict[str, Any]:
    """The JSON object ``gh`` printed, or an empty one when it printed anything else."""
    try:
        answer = json.loads(text or "")
    except json.JSONDecodeError:
        return {}
    return answer if isinstance(answer, dict) else {}


def _repository_nodes(answer: dict[str, Any]) -> dict[str, Any] | None:
    """The answer's nodes by alias, or None when it holds no repository data."""
    data = answer.get("data")
    repository = data.get("repository") if isinstance(data, dict) else None
    return repository if isinstance(repository, dict) else None


def _not_found(answer: dict[str, Any]) -> set[str]:
    """The aliases GitHub said name no issue and no pull request."""
    errors = answer.get("errors")
    found: set[str] = set()
    for error in errors if isinstance(errors, list) else []:
        path = error.get("path") if isinstance(error, dict) else None
        if isinstance(path, list) and path and error.get("type") == "NOT_FOUND":
            found.add(str(path[-1]))
    return found


def node_state(node: object) -> str:
    """The board state of one answered node, or "" when the answer is unclear."""
    if not isinstance(node, dict):
        return ""
    state = str(node.get("state") or "").upper()
    if node.get("__typename") == "PullRequest":
        return _PULL_REQUEST_STATES.get(state, "")
    if state == "CLOSED":
        return "not_planned" if str(node.get("stateReason") or "").upper() == "NOT_PLANNED" else "completed"
    return "open" if state == "OPEN" else ""
