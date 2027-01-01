"""Read who set ``ready`` and who edited the text of the ready issues (issue #5256).

The repository is public and the engine acts as the owner's user, so a
stranger's words must never steer it (DEL-R39, BOARD-R13). One GraphQL call
per look asks GitHub, for every ready issue at once, who added the newest
``ready`` label and who edited the title or body since. When GitHub does not
answer, every ready issue waits for that look instead of passing.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from dev_org.model.board.board_holds import DEVORG_LOGINS
from dev_org.model.names.labels import READY_LABEL

if TYPE_CHECKING:
    from dev_org.model.board.board import BoardIssue
    from dev_org.model.contracts.adapter_contracts.gateway import GhRunner

#: The most ready issues one call asks about; more ready issues take more calls.
TRUST_LIMIT = 100
#: The most calls one look makes, so a board of 500 ready issues is still asked whole.
TRUST_CALLS = 5
#: The newest timeline events and body edits read per issue.
_EVENTS = 50

_FIELDS = (
    f"timelineItems(last: {_EVENTS}, itemTypes: [LABELED_EVENT, RENAMED_TITLE_EVENT]) {{"
    " nodes { __typename ... on LabeledEvent { createdAt actor { login } label { name } }"
    " ... on RenamedTitleEvent { createdAt actor { login } } } }"
    f" userContentEdits(last: {_EVENTS}) {{ nodes {{ editedAt editor {{ login }} }} }}"
)


@dataclass(frozen=True)
class Trust:
    """What GitHub said about one ready issue: who set ``ready``, and whether a stranger edited it since."""

    ready_by_operator: bool
    edited_by_other: bool
    #: GitHub answered but showed no ``ready`` event, so the author decides.
    no_ready_event: bool = False


#: The facts of an issue GitHub did not answer for: it waits.
UNKNOWN = Trust(ready_by_operator=False, edited_by_other=True)
#: GitHub answered but showed no ``ready`` event for the issue. A brand-new
#: issue's label events can lag for half an hour or more, so the issue's own
#: author decides: the owner's or dev-org's issue passes, anyone else's waits
#: (issue #5326).
NO_READY_EVENT = Trust(ready_by_operator=False, edited_by_other=True, no_ready_event=True)


def trusted(login: str, *, owner: str) -> bool:
    """Whether a login is the owner or dev-org itself."""
    return login == owner or login in DEVORG_LOGINS


def query(repo: str, numbers: list[str]) -> str:
    """One GraphQL query asking about every number at once, each under its own alias."""
    owner, name = repo.split("/", maxsplit=1)
    issues = " ".join(f"i{number}: issue(number: {int(number)}) {{ {_FIELDS} }}" for number in numbers)
    return f'query {{ repository(owner: "{owner}", name: "{name}") {{ {issues} }} }}'


def _login(node: dict[str, Any], key: str) -> str:
    """The login under ``key`` of one event, or "" for a deleted account."""
    who = node.get(key)
    return str(who.get("login") or "") if isinstance(who, dict) else ""


def _nodes(issue: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """The nodes of one connection of the answer, or none."""
    connection = issue.get(key)
    nodes = connection.get("nodes") if isinstance(connection, dict) else None
    return [node for node in nodes or [] if isinstance(node, dict)]


def _is_ready_event(node: dict[str, Any]) -> bool:
    """Whether a timeline event added the ``ready`` label."""
    label = node.get("label")
    named = label.get("name") if isinstance(label, dict) else None
    return node.get("__typename") == "LabeledEvent" and named == READY_LABEL


def newest_ready_actor(issue: dict[str, Any]) -> str | None:
    """Who made the newest add of ``ready`` in one issue's answer ("" for a deleted account), or None."""
    ready_events = [n for n in _nodes(issue, "timelineItems") if _is_ready_event(n)]
    if not ready_events:
        return None
    return _login(max(ready_events, key=lambda n: str(n.get("createdAt") or "")), "actor")


def _edits(issue: dict[str, Any]) -> list[tuple[str, str]]:
    """Every title rename and body edit of one issue, as (time, login)."""
    renames = [n for n in _nodes(issue, "timelineItems") if n.get("__typename") == "RenamedTitleEvent"]
    edits = [(str(n.get("createdAt") or ""), _login(n, "actor")) for n in renames]
    body = _nodes(issue, "userContentEdits")
    return edits + [(str(n.get("editedAt") or ""), _login(n, "editor")) for n in body]


def judge(issue: dict[str, Any], *, owner: str) -> Trust:
    """The trust facts of one issue's answer.

    ``ready`` counts as the operator's only when its newest add was by the
    owner or dev-org. An edit by anyone else after that add holds the issue
    until a trusted login adds ``ready`` again.
    """
    ready_events = [n for n in _nodes(issue, "timelineItems") if _is_ready_event(n)]
    if not ready_events:
        return NO_READY_EVENT
    newest = max(ready_events, key=lambda n: str(n.get("createdAt") or ""))
    since = str(newest.get("createdAt") or "")
    strangers = [login for at, login in _edits(issue) if at > since and not trusted(login, owner=owner)]
    by_operator = trusted(_login(newest, "actor"), owner=owner)
    return Trust(ready_by_operator=by_operator, edited_by_other=bool(strangers))


def read_trust(gh_path: str, repo: str, numbers: list[str], *, run: GhRunner) -> dict[str, Trust]:
    """The trust facts of each ready issue, asked in calls of at most ``TRUST_LIMIT`` issues.

    One call used to ask about the first ``TRUST_LIMIT`` only, so once the
    board held more ready issues the newest were never asked about and waited
    as if a stranger had marked them (issue #5322). A call GitHub does not
    answer leaves only its own issues out, and they wait.
    """
    facts: dict[str, Trust] = {}
    for start in range(0, min(len(numbers), TRUST_LIMIT * TRUST_CALLS), TRUST_LIMIT):
        facts.update(_read_batch(gh_path, repo, numbers[start : start + TRUST_LIMIT], run=run))
    return facts


def _read_batch(gh_path: str, repo: str, asked: list[str], *, run: GhRunner) -> dict[str, Trust]:
    """The trust facts of one batch, from one call; empty when GitHub did not answer."""
    if not asked:
        return {}
    probe = run([gh_path, "api", "graphql", "-f", f"query={query(repo, asked)}"], repo=repo)
    if probe.returncode != 0:
        return {}
    try:
        answer = json.loads(probe.stdout)
    except ValueError:
        return {}
    data = answer.get("data") if isinstance(answer, dict) else None
    found = data.get("repository") if isinstance(data, dict) else None
    if not isinstance(found, dict):
        return {}
    owner = repo.split("/", maxsplit=1)[0]
    return {
        n: judge(found[f"i{n}"], owner=owner) if isinstance(found.get(f"i{n}"), dict) else NO_READY_EVENT
        for n in asked
    }


def with_trust(gh_path: str, repo: str, board: list[BoardIssue], *, run: GhRunner) -> list[BoardIssue]:
    """The board with each ready issue's trust facts set; an issue GitHub did not answer for waits."""
    numbers = [issue.external_id for issue in board if READY_LABEL in issue.labels]
    facts = read_trust(gh_path, repo, numbers, run=run)
    return [_trusting(issue, facts) for issue in board]


def _trusting(issue: BoardIssue, facts: dict[str, Trust]) -> BoardIssue:
    """One issue with its facts; an issue that is not ready is left as it is."""
    if READY_LABEL not in issue.labels:
        return issue
    found = facts.get(issue.external_id, UNKNOWN)
    if found.no_ready_event and not issue.in_inbox:
        return replace(issue, ready_by_operator=True, edited_by_other=False)
    return replace(issue, ready_by_operator=found.ready_by_operator, edited_by_other=found.edited_by_other)
