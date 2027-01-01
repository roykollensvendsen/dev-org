"""The parts of the status and next answers, one small function each (issue #2240).

:mod:`dev_org.entries.voice.look.data` assembles the two answers; this module shapes
each part of them from the board's issues: which issues run, what follows,
what ended today, why the pick was picked. Nothing here reads a file. A
part that lists issues takes ``objects``, the caller's way of turning issues
into the objects the answer carries.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from dev_org.entries.voice.look.records import LOCAL_ZONE
from dev_org.entries.voice.say import parse_time

Issue = dict[str, Any]
#: Turns a list of issues into the objects an answer carries.
Objects = Callable[[list[Issue]], list[dict[str, Any]]]

_RUNNING = ("running", "quiet")
_IN_FLIGHT = ("running", "quiet", "checking")
_FOLLOWING = ("ready", "waiting", "failed")


def masked(value: object, *, lost: bool) -> object:
    """The value, or None when the source that knows it is lost."""
    return None if lost else value


def open_issues(issues: list[Issue]) -> list[Issue]:
    """Every issue but the epics."""
    return [issue for issue in issues if issue.get("state") != "epic"]


def in_states(issues: list[Issue], states: tuple[str, ...]) -> list[Issue]:
    """The issues that stand in one of ``states``, in board order."""
    return [issue for issue in issues if issue.get("state") in states]


def needing(issues: list[Issue]) -> list[Issue]:
    """The issues that wait on the operator."""
    return [issue for issue in issues if isinstance(issue.get("needs"), dict)]


def _numbers(issues: list[Issue]) -> list[Any]:
    return [issue.get("issue") for issue in issues]


def _since_key(issue: Issue) -> tuple[bool, str]:
    since = issue.get("since")
    return (parse_time(since) is None, str(since))


def running_part(issues: list[Issue], lost: set[str], objects: Objects) -> tuple[list[Issue], dict[str, Any]]:
    """The running issues, oldest first, and the part that counts them."""
    running = in_states(issues, _RUNNING)
    if "engine" in lost:
        return running, {"count": None, "limit": 2, "issues": []}
    running.sort(key=_since_key)
    return running, {"count": len(running), "limit": 2, "issues": objects(running)}


def checking_part(issues: list[Issue], objects: Objects, *, board_lost: bool) -> dict[str, Any]:
    """The issues whose checks are running."""
    checking = in_states(issues, ("checking",))
    return {"count": masked(len(checking), lost=board_lost), "issues": objects(checking)}


def _following_key(issue: Issue) -> tuple[int, int, int]:
    priority = issue.get("priority")
    return (
        0 if issue.get("state") == "ready" else 1,
        priority if isinstance(priority, int) else 999,
        int(issue.get("issue") or 0),
    )


def next_part(issues: list[Issue], picked: object, objects: Objects, *, board_lost: bool) -> dict[str, Any]:
    """What follows: the ready issues first, by priority, then the waiting ones."""
    following = sorted(in_states(issues, _FOLLOWING), key=_following_key)
    ready = len(in_states(following, ("ready",)))
    return {
        "ready": masked(ready, lost=board_lost),
        "waiting": masked(len(following) - ready, lost=board_lost),
        "pick": masked(picked, lost=board_lost),
        "issues": objects(following),
    }


def _midnight(now: datetime) -> datetime:
    """The start of the operator's day, in UTC."""
    local = now.astimezone(LOCAL_ZONE).replace(hour=0, minute=0, second=0, microsecond=0)
    return local.astimezone(UTC)


def _ended_today(issue: Issue, state: str, midnight: datetime) -> bool:
    since = parse_time(issue.get("since"))
    return issue.get("state") == state and since is not None and since >= midnight


def _ended_count(issues: list[Issue], state: str, midnight: datetime, lost: set[str]) -> int | None:
    if "log" in lost:
        return None
    return sum(1 for issue in issues if _ended_today(issue, state, midnight))


def _done_today(issue: Issue, now: datetime, midnight: datetime) -> bool:
    return issue.get("state") == "done" and (parse_time(issue.get("since")) or now) >= midnight


def today_part(issues: list[Issue], lost: set[str], now: datetime, objects: Objects) -> dict[str, Any]:
    """What merged, failed and partly landed since midnight."""
    midnight = _midnight(now)
    done = [issue for issue in issues if _done_today(issue, now, midnight)]
    return {
        "merged": masked(len(done), lost="board" in lost),
        "failed": _ended_count(issues, "failed", midnight, lost),
        "partial": _ended_count(issues, "partial", midnight, lost),
        "issues": objects(done),
    }


def loop_part(loop: dict[str, Any]) -> dict[str, Any]:
    """The loop's state and why it stands so."""
    return {
        "state": loop.get("state"),
        "since": loop.get("at") or loop.get("since"),
        "why": loop.get("cause_detail"),
        "cause_spoken": loop.get("cause_spoken"),
        "cause_detail": loop.get("cause_detail"),
    }


def needs_items(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The issues among the needs entries, by number and name."""
    return [
        {"issue": entry.get("issue"), "short_name": entry.get("short_name"), "title": entry.get("title")}
        for entry in entries
        if entry.get("issue") is not None
    ]


def waiting_for_loop(issues: list[Issue]) -> list[Issue]:
    """The issues that wait only for the loop to run."""
    return [issue for issue in in_states(issues, ("waiting",)) if issue.get("waiting_reason") == "loop"]


def _outranks(priority: int, other: object) -> bool:
    return isinstance(other, int) and priority < other


def _beats_all(picked: Issue, ready: list[Issue]) -> bool:
    priority = picked.get("priority")
    others = [issue for issue in ready if issue.get("issue") != picked.get("issue")]
    if not others or not isinstance(priority, int):
        return False
    return all(_outranks(priority, issue.get("priority")) for issue in others)


def why_kind(picked: Issue | None, ready: list[Issue]) -> str | None:
    """Why the pick was picked: the only ready one, the highest priority, or the lowest number."""
    if picked is None:
        return None
    if len(ready) == 1:
        return "only_ready"
    if _beats_all(picked, ready):
        return "highest_priority"
    return "lowest_number"


def why_text(picked: Issue | None, kind: str | None) -> object:
    """The reason for the pick, in words."""
    if kind == "only_ready":
        return "the only ready issue"
    if not picked:
        return None
    return picked.get("issue") and f"priority {picked.get('priority')}"


def tied_count(picked: Issue | None, ready: list[Issue]) -> int:
    """How many ready issues share the pick's priority."""
    if picked is None:
        return 0
    return sum(1 for issue in ready if issue.get("priority") == picked.get("priority"))


def pick_issue(picked: Issue | None) -> dict[str, Any] | None:
    """The pick by number, name and priority."""
    if not picked:
        return None
    return {
        "issue": picked.get("issue"),
        "short_name": picked.get("short_name"),
        "title": picked.get("title"),
        "priority": picked.get("priority"),
        "state": "ready",
    }


def next_when(loop_state: object) -> str:
    """When the loop starts the pick."""
    if loop_state == "running":
        return "at the next look, within 60s"
    return "when the loop starts again"


def by_cause(issues: list[Issue], all_issues: list[Issue]) -> dict[str, list[Any]]:
    """Every other open issue, by why it is not the pick."""
    return {
        "in_flight": _numbers(in_states(issues, _IN_FLIGHT)),
        "waiting": _numbers(in_states(issues, ("waiting",))),
        "needs_you": _numbers(needing(issues)),
        "epic": _numbers(in_states(all_issues, ("epic",))),
    }


def next_counts(issues: list[Issue], ready: list[Issue], picked: Issue | None) -> dict[str, int]:
    """How many open issues stand in each state, the pick left out of the ready ones."""
    return {
        "running": len(in_states(issues, _RUNNING)),
        "checking": len(in_states(issues, ("checking",))),
        "ready": max(len(ready) - (1 if picked else 0), 0),
        "waiting": len(in_states(issues, ("waiting",))),
        "failed": len(in_states(issues, ("failed",))),
        "needs_you": len(needing(issues)),
    }
