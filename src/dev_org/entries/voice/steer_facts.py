"""Reads the facts a steer answer needs out of one snapshot of the board.

Every function takes a snapshot, or a value from one, and returns a value.
None of them changes anything. :mod:`dev_org.entries.voice.steer` carries out what
was spoken, and imports this file, never the other way round.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from dev_org.entries.voice.say import parse_time

_RUNNING_STATES = ("running", "quiet")


def _iso(moment: datetime | None) -> str | None:
    """An ISO 8601 time in UTC, or None."""
    return (
        moment.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z") if moment else None
    )


def _lost_sources(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """The sources that cannot be read, in the fixed order."""
    lost: list[dict[str, Any]] = []
    sources = snapshot.get("sources") or {}
    for name in ("log", "board", "engine"):
        source = sources.get(name) or {}
        if source.get("state") == "unreachable":
            lost.append({"source": name, "since": source.get("since")})
    return lost


def _source_states(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The three sources as an answer carries them."""
    sources = snapshot.get("sources") or {}
    return {name: str((sources.get(name) or {}).get("state") or "ok") for name in ("log", "board", "engine")}


def _unreachable_since(snapshot: dict[str, Any]) -> str | None:
    """When the oldest loss still going on began, or None."""
    moments = [
        moment for item in _lost_sources(snapshot) if (moment := parse_time(item.get("since"))) is not None
    ]
    return _iso(min(moments)) if moments else None


def _issues(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """The board's issues, epics left in for the caller to refuse."""
    return [issue for issue in (snapshot.get("issues") or []) if isinstance(issue, dict)]


def _find(snapshot: dict[str, Any], number: int | None) -> dict[str, Any] | None:
    """The issue of that number, or None."""
    if number is None:
        return None
    for issue in _issues(snapshot):
        if issue.get("issue") == number and issue.get("state") != "epic":
            return issue
    return None


def _issue_context(issue: dict[str, Any] | None) -> dict[str, Any] | None:
    """One issue as a steer answer's fields name it."""
    if issue is None:
        return None
    raw_needs = issue.get("needs")
    needs = raw_needs if isinstance(raw_needs, dict) else {}
    return {
        "issue": issue.get("issue"),
        "short_name": issue.get("short_name"),
        "title": issue.get("title"),
        "state": issue.get("state"),
        "attempt": issue.get("attempt"),
        "since": issue.get("since"),
        "seen_at": issue.get("seen_at"),
        "needs_kind": needs.get("kind"),
        "needs_asks": needs.get("asks"),
        "needs_since": needs.get("since"),
        "needs_by_voice": bool(needs.get("by_voice")),
        "needs_read_first": needs.get("read_first"),
        "needs_answer_with": needs.get("answer_with"),
    }


def _running(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """What is running, longest-standing first."""
    running = [issue for issue in _issues(snapshot) if issue.get("state") in _RUNNING_STATES]
    running.sort(key=lambda issue: (parse_time(issue.get("since")) is None, str(issue.get("since"))))
    return running


def _ready(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """The ready issues, in pick order: priority, then lowest number."""
    ready = [issue for issue in _issues(snapshot) if issue.get("state") == "ready"]

    def key(issue: dict[str, Any]) -> tuple[int, int]:
        priority = issue.get("priority")
        return (priority if isinstance(priority, int) else 999, int(issue.get("issue") or 0))

    return sorted(ready, key=key)


def _loop_context(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The loop as a steer answer's fields name it."""
    loop = snapshot.get("loop") or {}
    return {
        "state": loop.get("state"),
        "since": loop.get("since"),
        "at": loop.get("at"),
        "cause_spoken": loop.get("cause_spoken"),
        "cause_detail": loop.get("cause_detail"),
        "needs_operator": bool(loop.get("needs_operator")),
        "needs_asks": loop.get("needs_asks"),
    }


def _needs_count(snapshot: dict[str, Any]) -> int:
    """How many things need the operator in these records."""
    count = len(_waiting(snapshot))
    if (snapshot.get("loop") or {}).get("needs_operator"):
        count += 1
    return count


def _waiting(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """The issues, epics left out, that have a need waiting on the operator."""
    return [
        issue
        for issue in _issues(snapshot)
        if issue.get("state") != "epic" and isinstance(issue.get("needs"), dict)
    ]


def _need_age_key(issue: dict[str, Any]) -> tuple[bool, str]:
    """Sort key for a waiting issue: timed needs first, then oldest first."""
    since = (issue.get("needs") or {}).get("since") or issue.get("since")
    return (parse_time(since) is None, str(since))


def _first_need(snapshot: dict[str, Any]) -> dict[str, Any] | None:
    """The oldest thing that needs the operator, with its kind."""
    waiting = sorted(_waiting(snapshot), key=_need_age_key)
    if not waiting:
        return None
    issue = waiting[0]
    context = _issue_context(issue) or {}
    context["kind"] = (issue.get("needs") or {}).get("kind")
    return context


def _first_question(snapshot: dict[str, Any]) -> dict[str, Any] | None:
    """The first issue in board order with a question waiting."""
    for issue in _issues(snapshot):
        raw_needs = issue.get("needs")
        needs = raw_needs if isinstance(raw_needs, dict) else {}
        if needs.get("kind") == "question":
            return _issue_context(issue)
    return None


def _loop_data(snapshot: dict[str, Any], action: str) -> dict[str, Any]:
    """The loop fields a step-one or already-there answer carries."""
    ready = _ready(snapshot)
    return {
        "action": action,
        "loop": _loop_context(snapshot),
        "running": [_issue_context(issue) for issue in _running(snapshot)],
        "checking_count": sum(1 for issue in _issues(snapshot) if issue.get("state") == "checking"),
        "ready_issues": [_issue_context(issue) for issue in ready],
        "pick": _issue_context(ready[0]) if ready else None,
    }


def _needs_of(issue: dict[str, Any] | None) -> dict[str, Any] | None:
    """What an issue waits on the operator for, or None."""
    needs = issue.get("needs") if issue is not None else None
    return needs if isinstance(needs, dict) else None


def _question_of(issue: dict[str, Any] | None) -> dict[str, Any] | None:
    """The question an issue waits on, or None."""
    needs = _needs_of(issue)
    return needs if needs is not None and needs.get("kind") == "question" else None


def _loop_already(action: str | None, snapshot: dict[str, Any]) -> bool:
    """Whether the loop already is where the action would take it."""
    state = (snapshot.get("loop") or {}).get("state")
    return (action == "start" and state == "running") or (action == "stop" and state in ("stopped", "lost"))


def _candidates(action: str, snapshot: dict[str, Any]) -> list[dict[str, Any] | None]:
    """The issues a step one without a number could have meant."""
    if action == "say":
        return [_issue_context(issue) for issue in _running(snapshot)]
    return [_issue_context(issue) for issue in _issues(snapshot) if _question_of(issue) is not None]
