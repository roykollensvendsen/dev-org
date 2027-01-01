"""The detail card of one node of the dependency graph: why one issue waits.

``dev-org graph --detail <issue>`` prints, for one open issue, its title and
number, its priority and labels, its graph state and the reason for it, what
it waits for, the delivery holding it, its last event and the state of its
pull request (issue #1251, split from issue #550).

Every field is read from what dev-org already has: the board, the graph the
``graph`` command builds, and the store's log. A field with no data says
``none``; a field the log cannot answer (no store) says ``unknown``. Nothing
is guessed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.core.observe.graph.graph_door import eligible
from dev_org.entries.commands import status as _status

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from dev_org.core.observe.graph.graph_door import BoardIssue
    from dev_org.entries.commands.status.gather import StatusRecords
    from dev_org.foundation.state.models import Attempt, Event

NONE = "none"
UNKNOWN = "unknown"

#: The repository whose pull requests the card links to.
PULL_URL = "https://github.com/roykollensvendsen/dev-org/pull/{pr}"

#: The pull-request events of the log, in the order a pull request lives them.
_PR_EVENTS = frozenset({"pr.opened", "pr.checks", "pr.blocked", "pr.merged"})


def _events(store: StatusRecords, number: int) -> list[Event]:
    """Every event the log holds for the issue's tasks, oldest first."""
    events: list[Event] = []
    for task in store.all_tasks():
        if _status._issue_number(task.id, task.external_id) == str(number):
            events.extend(store.events_for_task(task.id))
    return sorted(events, key=lambda event: event.occurred_at)


def _when(event: Event) -> str:
    return event.occurred_at.strftime("%Y-%m-%d %H:%M UTC")


def _last_event(store: StatusRecords | None, events: list[Event]) -> str:
    if store is None:
        return UNKNOWN
    if not events:
        return NONE
    newest = events[-1]
    return f"{newest.event_type} at {_when(newest)}"


def _pr_state(event: Event) -> str:
    """What one pull-request event says about the pull request's state."""
    payload = event.payload if isinstance(event.payload, dict) else {}
    if event.event_type == "pr.merged":
        return "merged"
    if event.event_type == "pr.blocked":
        reason = payload.get("reason")
        detail = payload.get("detail")
        said = ": ".join(str(part) for part in (reason, detail) if part)
        return f"blocked ({said})" if said else "blocked"
    if event.event_type == "pr.checks":
        return f"open, checks {payload.get('outcome') or UNKNOWN}"
    return "open"


def _pull_request(issue: BoardIssue, store: StatusRecords | None, events: list[Event]) -> str:
    """The newest pull request the log names for the issue, with its state and link."""
    number: str | None = None
    state = ""
    for event in events:
        if event.event_type not in _PR_EVENTS:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        pr = payload.get("pr")
        if not isinstance(pr, (int, str)) or not str(pr).isdigit():
            continue
        if str(pr) != number:
            number = str(pr)
        state = _pr_state(event)
    if number is not None:
        return f"#{number} {state}  {PULL_URL.format(pr=number)}"
    if issue.has_open_pr:
        return f"open, number {UNKNOWN}"
    return UNKNOWN if store is None else NONE


def _delivery(store: StatusRecords | None, attempt: Attempt | None) -> str:
    """The attempt holding the issue now: one that runs or waits for an answer."""
    if store is None:
        return UNKNOWN
    if attempt is None or attempt.status not in {"running", "waiting"}:
        return NONE
    started = attempt.started_at.strftime("%Y-%m-%d %H:%M UTC")
    return f"attempt {attempt.id} ({attempt.status}) by {attempt.agent_id}, started {started}"


def _reason(issue: BoardIssue, row: Mapping[str, Any], facts: Mapping[str, Any], status_state: str) -> str:
    """Why the issue is in its graph state, in the words the checks give."""
    for circle in facts["circles"]:
        if row["issue"] in circle["members"]:
            return f"in the circle {circle['text']}"
    if status_state in {"waiting", "ready"}:
        return eligible(issue) or "ready to be picked"
    return status_state or NONE


def _status_state(issue: BoardIssue, store: StatusRecords | None) -> str:
    """The state ``dev-org status`` gives the issue, or an empty string."""
    blocks = _status._classify([issue], store, now=_status._now())
    for entries in blocks.values():
        for _issue, _attempt, state in entries:
            return str(state)
    return ""


def _find(
    number: int, issues: list[BoardIssue], facts: Mapping[str, Any]
) -> tuple[BoardIssue, Mapping[str, Any]] | None:
    """The issue on the board and its row in the graph's facts, or None when either is missing."""
    issue = next((i for i in issues if i.external_id == str(number)), None)
    row = next((r for r in facts["issues"] if r["issue"] == number), None)
    return None if issue is None or row is None else (issue, row)


def _priority(issue: BoardIssue) -> str:
    return next((label for label in sorted(issue.labels) if label.startswith("prio:")), NONE)


def _listed(words: Iterable[str]) -> str:
    """The words with commas between them, or ``none`` when there are none."""
    return ", ".join(words) or NONE


def card(
    number: int, issues: list[BoardIssue], store: StatusRecords | None, facts: Mapping[str, Any]
) -> dict[str, str] | None:
    """The card of one issue as named fields, or None when the board has no such open issue."""
    found = _find(number, issues, facts)
    if found is None:
        return None
    issue, row = found
    events = _events(store, number) if store is not None else []
    return {
        "issue": f"#{number} {issue.title}",
        "priority": _priority(issue),
        "labels": _listed(sorted(issue.labels)),
        "state": row["state"],
        "reason": _reason(issue, row, facts, _status_state(issue, store)),
        "waits for": _listed(f"#{n}" for n in row["waits_on"]),
        "delivery": _delivery(store, _status._attempt_of(store, str(number))),
        "last event": _last_event(store, events),
        "pull request": _pull_request(issue, store, events),
    }


def lines(fields: Mapping[str, str]) -> list[str]:
    """The card as text: one field per line, the names aligned."""
    width = max(len(name) for name in fields)
    return [f"{name + ':':<{width + 1}} {value}" for name, value in fields.items()]
