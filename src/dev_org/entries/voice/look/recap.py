"""The fields of ``devorg_recap``, built in small steps.

A recap covers today, last night or yesterday. It names the issues
worked on in that window, which of them failed, how many stand in each
state, whether the loop ran, and what waits for the operator now.
:class:`dev_org.entries.voice.look.service.LookService` calls :func:`recap_answer`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.entries.voice.look.data import (
    _issue_object,
    _needs_count,
    _needs_object,
    _recap_bounds,
    _sorted_needs_issues,
)
from dev_org.entries.voice.look.records import _by_number, _effective_issues, _iso, _lost_list
from dev_org.entries.voice.say import parse_time

if TYPE_CHECKING:
    from datetime import datetime

PERIODS = ("today", "night", "yesterday")
WORKED_GROUPS = ("started", "retried", "done", "opened", "failed", "needs_you")

Answer = tuple[str, str | None, dict[str, Any]]


def _bad_period(raw: object) -> Answer:
    """A period the recap does not know, refused with empty fields."""
    data = {
        "period": raw,
        "worked_on": None,
        "worked_on_details": [],
        "by_state": {},
        "failed": [],
        "done_details": [],
        "loop_ran": None,
        "needs_you_count": None,
        "needs_items": [],
        "unreachable": [],
    }
    return "bad_input", "bad_input", data


def _window_events(snapshot: dict[str, Any], start: datetime, end: datetime) -> list[dict[str, Any]]:
    """The events about one issue that fall inside the window."""
    kept = []
    for event in snapshot.get("events") or []:
        at = parse_time(event.get("at"))
        if at is None or not isinstance(event.get("issue"), int):
            continue
        if start <= at < end:
            kept.append(event)
    return kept


def _issues_in(events: list[dict[str, Any]], groups: tuple[str, ...]) -> list[int]:
    """The issue numbers of events in the given groups, once each, sorted."""
    return sorted({int(event["issue"]) for event in events if event.get("group") in groups})


def _detail(snapshot: dict[str, Any], issue: dict[str, Any], now: datetime) -> dict[str, Any]:
    """One worked-on issue as the recap describes it."""
    return {
        "issue": issue.get("issue"),
        "short_name": issue.get("short_name"),
        "title": issue.get("title"),
        "state": issue.get("state"),
        "needs": _needs_object(issue),
        "object": _issue_object(snapshot, issue, now),
    }


def _details(snapshot: dict[str, Any], worked: list[int], now: datetime) -> list[dict[str, Any]]:
    """The worked-on issues the board still knows, in number order."""
    by_number = _by_number(_effective_issues(snapshot))
    found = [by_number.get(number) for number in worked]
    return [_detail(snapshot, issue, now) for issue in found if issue]


def _count_by_state(details: list[dict[str, Any]]) -> dict[str, int]:
    """How many worked-on issues stand in each state, in first-seen order."""
    by_state: dict[str, int] = {}
    for detail in details:
        state = str(detail.get("state"))
        by_state[state] = by_state.get(state, 0) + 1
    return by_state


def _in_window(moment: datetime | None, start: datetime, end: datetime) -> bool:
    """Whether a moment, when known, falls inside the window."""
    if moment is None:
        return False
    return start <= moment < end


def _loop_ran(snapshot: dict[str, Any], start: datetime, end: datetime) -> bool:
    """Whether the log shows the loop in the window, or the loop began in it.

    A loop event with no readable time counts as inside the window,
    as it always has.
    """
    for event in snapshot.get("events") or []:
        if event.get("group") != "loop":
            continue
        if _in_window(parse_time(event.get("at")) or start, start, end):
            return True
    since = parse_time((snapshot.get("loop") or {}).get("since"))
    return _in_window(since, start, end)


def _needs_item(issue: dict[str, Any]) -> dict[str, Any]:
    """One issue that waits for the operator, with the kind of wait."""
    needs = issue.get("needs") or {}
    return {
        "issue": issue.get("issue"),
        "short_name": issue.get("short_name"),
        "title": issue.get("title"),
        "kind": needs.get("kind"),
    }


def _done_item(detail: dict[str, Any]) -> dict[str, Any]:
    """One finished issue, named for the recap's done list."""
    return {
        "issue": detail.get("issue"),
        "short_name": detail.get("short_name"),
        "title": detail.get("title"),
    }


def _recap_data(snapshot: dict[str, Any], now: datetime, period: str) -> dict[str, Any]:
    """Every field of a recap over a known period."""
    start, end = _recap_bounds(period, now)
    issues = [issue for issue in _effective_issues(snapshot) if issue.get("state") != "epic"]
    events = _window_events(snapshot, start, end)
    worked = _issues_in(events, WORKED_GROUPS)
    details = _details(snapshot, worked, now)
    return {
        "period": period,
        "from": _iso(start),
        "to": _iso(end),
        "worked_on": worked,
        "worked_on_details": details,
        "by_state": _count_by_state(details),
        "failed": _issues_in(events, ("failed",)),
        "done_details": [_done_item(detail) for detail in details if detail.get("state") == "done"],
        "loop_ran": _loop_ran(snapshot, start, end),
        "needs_you_count": _needs_count(snapshot, issues),
        "needs_items": [_needs_item(issue) for issue in _sorted_needs_issues(issues)],
        "ready_count": sum(1 for issue in issues if issue.get("state") == "ready"),
        "short_names": {str(detail.get("issue")): detail.get("short_name") for detail in details},
        "loop": snapshot.get("loop") or {},
        "unreachable": _lost_list(snapshot),
    }


def _mask_log_facts(data: dict[str, Any]) -> None:
    """Null what only the log knows, when it cannot be read (VOICE-R13).

    The worked-on issues, their states, the failures and whether the
    loop ran all come from the log's events; an empty list would sound
    like a quiet day.
    """
    data.update(
        worked_on=None,
        worked_on_details=[],
        by_state=None,
        failed=None,
        done_details=[],
        loop_ran=None,
        short_names={},
    )


def _mask_lost_facts(data: dict[str, Any]) -> None:
    """Null what each lost source alone knows (VOICE-R13).

    Readiness hangs on dependencies, which only the board knows, so a
    lost board leaves the ready count unknown, as the status answer does.
    """
    lost = {item["source"] for item in data["unreachable"]}
    if "log" in lost:
        _mask_log_facts(data)
    if "board" in lost:
        data["ready_count"] = None


def recap_answer(snapshot: dict[str, Any], now: datetime, args: dict[str, Any]) -> Answer:
    """A day, a night or yesterday: what was worked on, by state."""
    raw = args.get("period")
    period = "today" if raw is None else raw
    if period not in PERIODS:
        return _bad_period(raw)
    data = _recap_data(snapshot, now, str(period))
    _mask_lost_facts(data)
    return ("ok", None, data) if data["worked_on"] else ("nothing", None, data)
