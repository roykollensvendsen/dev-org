"""The snapshot data builders: the fields each look tool answers with (VOICE-R1).

Each builder takes a snapshot that :mod:`dev_org.entries.voice.look.records` read
and masked, and shapes the object one look tool carries: status, one
delivery, the next pick, what needs the operator, what is new, a recap,
and the null fields of an answer no source gave in time. Nothing here
reads a file or changes a record; :class:`dev_org.entries.voice.look.service.LookService`
chooses the builder for each call.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from dev_org.entries.voice.look import board
from dev_org.entries.voice.look.lines import _issue_line
from dev_org.entries.voice.look.records import (
    _PROJECT,
    FIRST_COVERAGE,
    GROUP_PRIORITY,
    LOCAL_ZONE,
    SOURCE_ORDER,
    _all_lost,
    _by_number,
    _effective_issues,
    _iso,
    _lost_list,
    _lost_names,
    _lost_reason,
    _pick_of,
    parse_issue,
)
from dev_org.entries.voice.say import parse_time

_NIGHT_START_HOUR = 22


def _needs_object(issue: dict[str, Any]) -> dict[str, Any] | None:
    """The needs of one issue, in the shape every surface shares."""
    needs = issue.get("needs")
    if not isinstance(needs, dict):
        return None
    return {
        "kind": needs.get("kind"),
        "asks": needs.get("asks"),
        "read_first": needs.get("read_first"),
        "answer_with": needs.get("answer_with"),
    }


_LOOP_REASONS = {"stopped": "loop_stopped", "lost": "loop_lost"}


def _issue_reason(snapshot: dict[str, Any], issue: dict[str, Any]) -> object:
    """Why an issue waits: a ready issue waits on a stopped or lost loop first."""
    loop_state = (snapshot.get("loop") or {}).get("state")
    if issue.get("state") == "ready" and loop_state in ("stopped", "lost"):
        return _LOOP_REASONS[str(loop_state)]
    return issue.get("waiting_reason")


def _pr_detail(issue: dict[str, Any]) -> dict[str, Any] | None:
    """The pull request an issue carries, or None when it has none."""
    pr = issue.get("pr")
    return pr if isinstance(pr, dict) and pr else None


def _waits_details(snapshot: dict[str, Any], waits: list[Any]) -> list[dict[str, Any]]:
    """The first issue this one waits for, named, or nothing when it is not on the board."""
    if not waits:
        return []
    blocked = _by_number(_effective_issues(snapshot)).get(waits[0])
    if not blocked:
        return []
    return [{key: blocked.get(key) for key in ("issue", "short_name", "title")}]


def _issue_object(
    snapshot: dict[str, Any],
    issue: dict[str, Any],
    now: datetime,
    *,
    picked: int | None = None,
) -> dict[str, Any]:
    """One issue as the status and show objects carry it: fourteen fields, plus its short name."""
    waits = issue.get("waits_for") or []
    pr_detail = _pr_detail(issue)
    return {
        "issue": issue.get("issue"),
        "title": issue.get("title"),
        "short_name": issue.get("short_name"),
        "state": issue.get("state"),
        "line": _issue_line(issue, now, picked),
        "line3": None,
        "priority": issue.get("priority"),
        "attempt": issue.get("attempt"),
        "failed_attempts": issue.get("failed_attempts"),
        "since": issue.get("since") if "log" not in _lost_names(snapshot) else None,
        "seen_at": issue.get("seen_at"),
        "pr": pr_detail.get("number") if pr_detail else None,
        "pr_detail": pr_detail,
        "waits_for": list(waits),
        "waits_details": _waits_details(snapshot, waits),
        "reason": _issue_reason(snapshot, issue),
        "needs": _needs_object(issue),
        "task_id": f"t-GH-{issue.get('issue')}",
        "is_pick": picked is not None and picked == issue.get("issue"),
        "waiting_reason": issue.get("waiting_reason"),
        "criteria_met": issue.get("criteria_met"),
        "criteria_total": issue.get("criteria_total"),
    }


def _source_objects(snapshot: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The three sources as data objects, as CLI-E21 carries them."""
    sources = snapshot.get("sources") or {}
    return {name: _source_object(sources.get(name) or {}, now) for name in SOURCE_ORDER}


#: Two looks at the default 60-second look interval: the one threshold of CLI-R17,
#: the same as the status header's. A record names its own with ``stale_after_s``
#: when the settings' look interval is longer.
STALE_AFTER_S = 120.0


def source_state(source: dict[str, Any], now: datetime) -> str:
    """A source's state at ``now``: an ``ok`` one whose last good read is two looks old is ``stale``."""
    state = str(source.get("state") or "ok")
    read_at = parse_time(source.get("read_at"))
    if state != "ok" or read_at is None:
        return state
    limit = float(source.get("stale_after_s") or STALE_AFTER_S)
    return "stale" if (now - read_at).total_seconds() > limit else state


def _source_object(source: dict[str, Any], now: datetime) -> dict[str, Any]:
    """One source as a data object: its state, when it was read, and why."""
    state = source_state(source, now)
    return {
        "state": state,
        "read_at": _source_read_at(source, state, now),
        "why": source.get("why"),
        "why_spoken": source.get("why_spoken"),
        "since": source.get("since") if state == "unreachable" else None,
    }


def _source_read_at(source: dict[str, Any], state: object, now: datetime) -> object:
    """When a source was read: now for a fresh one, its since for a stale one without a time."""
    if state == "ok" and "read_at" not in source:
        return _iso(now)
    if state == "stale" and not source.get("read_at") and source.get("since"):
        return source.get("since")
    return source.get("read_at")


def _needs_entries(
    snapshot: dict[str, Any], issues: list[dict[str, Any]], now: datetime
) -> list[dict[str, Any]]:
    """Every item that waits on the operator, oldest first, a paused loop last."""
    entries = [_issue_object(snapshot, issue, now) for issue in _sorted_needs_issues(issues)]
    loop = snapshot.get("loop") or {}
    if loop.get("needs_operator"):
        entries.append(
            {
                "issue": None,
                "title": None,
                "short_name": None,
                "state": "needs you",
                "line": "needs you: paused",
                "line3": None,
                "priority": None,
                "attempt": None,
                "failed_attempts": 0,
                "since": loop.get("since"),
                "seen_at": None,
                "pr": None,
                "waits_for": [],
                "waits_details": [],
                "reason": None,
                "needs": {
                    "kind": "stopped",
                    "asks": loop.get("needs_asks"),
                    "read_first": None,
                    "answer_with": "dev-org start",
                },
                "task_id": None,
                "is_pick": False,
                "waiting_reason": None,
                "criteria_met": None,
                "criteria_total": None,
            }
        )
    return entries


def _needs_count(snapshot: dict[str, Any], issues: list[dict[str, Any]]) -> int | None:
    """How many things need the operator, or None when the board is lost."""
    if "board" in _lost_names(snapshot):
        return None
    count = sum(1 for issue in issues if isinstance(issue.get("needs"), dict))
    if (snapshot.get("loop") or {}).get("needs_operator"):
        count += 1
    return count


def _needs_since(issue: dict[str, Any]) -> object:
    """When a need began, from the need or the state it stands in."""
    needs = issue.get("needs") or {}
    return needs.get("since") or issue.get("since")


def _oldest_need_key(issue: dict[str, Any]) -> tuple[bool, float, int]:
    """Oldest first by the moment, not its text; no time last; then by number, as ``dev-org status``."""
    moment = parse_time(_needs_since(issue))
    number = issue.get("issue")
    return (moment is None, moment.timestamp() if moment else 0.0, number if isinstance(number, int) else 0)


def _sorted_needs_issues(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The issues that need the operator, oldest first (VOICE-R15)."""
    waiting = [issue for issue in issues if isinstance(issue.get("needs"), dict)]
    return sorted(waiting, key=_oldest_need_key)


def _status_data(snapshot: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The object of ``dev-org status --json``, masked where a source is lost."""
    lost = _lost_names(snapshot)
    board_lost = "board" in lost
    issues = board.open_issues(_effective_issues(snapshot))
    picked_issue = _pick_of(issues)
    picked = picked_issue.get("issue") if picked_issue else None

    def objects(group: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [_issue_object(snapshot, issue, now, picked=picked) for issue in group]

    running, running_part = board.running_part(issues, lost, objects)
    needs_entries = _needs_entries(snapshot, issues, now)
    needs_count = _needs_count(snapshot, issues)
    loop = snapshot.get("loop") or {}
    return {
        "schema": "dev-org.status.v1",
        "project": snapshot.get("project") or _PROJECT,
        "read_at": _iso(now),
        "needs_you_count": needs_count,
        "count_is_complete": not lost,
        "open_count": board.masked(len(issues), lost=board_lost),
        "loop": board.loop_part(loop),
        "sources": _source_objects(snapshot, now),
        "unreachable": _lost_list(snapshot),
        "running": running_part,
        "checking": board.checking_part(issues, objects, board_lost=board_lost),
        "next": board.next_part(issues, picked, objects, board_lost=board_lost),
        "today": board.today_part(issues, lost, now, objects),
        "needs_you": {"count": needs_count, "issues": needs_entries},
        "needs_items": board.needs_items(needs_entries),
        "waiting_for_loop": objects(board.waiting_for_loop(issues)),
        "was_running": objects(running) if loop.get("state") == "lost" else [],
    }


def _rows_of(issue: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    """The show rows of one issue (CLI-R22), as far as its sources allow."""
    lost = _lost_names(snapshot)
    commits = issue.get("commits") or {}
    if "log" in lost:
        commits_row = None
        latest = None
        try_count = None
    else:
        try_count = commits.get("count")
        commits_row = {
            "count": try_count,
            "newest_at": commits.get("newest_at"),
            "newest": (
                {
                    "subject": commits.get("newest_subject"),
                    "files": commits.get("newest_files"),
                    "at": commits.get("newest_at"),
                }
                if commits.get("newest_at")
                else None
            ),
        }
        latest = (
            {
                "at": issue.get("seen_at"),
                "word": "edited" if "edited" in str(issue.get("seen_text") or "") else "did",
                "text": issue.get("seen_text"),
                "spoken": issue.get("seen_text"),
                "claimed": True,
            }
            if issue.get("seen_at")
            else None
        )
    ended = issue.get("since") if issue.get("state") in ("done", "partial", "failed") else None
    return {
        "attempt": {
            "number": issue.get("attempt") if "log" not in lost else None,
            "failed": issue.get("failed_attempts"),
            "limit": 3,
            "engine": issue.get("engine"),
            "model": issue.get("model"),
            "node": issue.get("node"),
            "ended": ended,
        },
        "used": issue.get("used"),
        "branch": issue.get("branch"),
        "commits": commits_row,
        "checks": issue.get("checks") if "board" not in lost else {"local": None, "pr": None, "run": False},
        "ready": None,
        "waits": None,
        "latest": latest,
    }


def _delivery_data(
    snapshot: dict[str, Any], now: datetime, number: int
) -> tuple[str, str | None, dict[str, Any]]:
    """One issue as ``dev-org show --json`` carries it, with its rows."""
    issues = _effective_issues(snapshot)
    by_number = _by_number(issues)
    found = by_number.get(number)
    picked_issue = _pick_of([issue for issue in issues if issue.get("state") != "epic"])
    picked = picked_issue.get("issue") if picked_issue else None
    ready_issue = (
        {"issue": picked, "short_name": picked_issue.get("short_name"), "title": picked_issue.get("title")}
        if picked_issue
        else None
    )
    if found is None:
        return _delivery_not_found(snapshot, now, number, ready_issue)
    lost_reason = _lost_reason(snapshot)
    if _all_lost(snapshot):
        lost_reason = "timeout"
    object_ = _issue_object(snapshot, found, now, picked=picked)
    object_["rows"] = _rows_of(found, snapshot)
    object_["short_name"] = found.get("short_name")
    data = {
        "schema": "dev-org.issue.v1",
        "project": snapshot.get("project") or _PROJECT,
        "read_at": _iso(now),
        "issue": number,
        "exists": True,
        "ready_issue": ready_issue,
        "issue_object": object_,
        **object_,
        "unreachable": _lost_list(snapshot),
    }
    if lost_reason:
        return "unreachable", lost_reason, data
    return "ok", None, data


def _delivery_not_found(
    snapshot: dict[str, Any], now: datetime, number: int, ready_issue: dict[str, Any] | None
) -> tuple[str, str | None, dict[str, Any]]:
    """An issue the board does not hold; unknown, not missing, while the board is lost (VOICE-R13)."""
    board_lost = "board" in _lost_names(snapshot)
    data = {
        "schema": "dev-org.issue.v1",
        "project": snapshot.get("project") or _PROJECT,
        "read_at": _iso(now),
        "issue": number,
        "exists": None if board_lost else False,
        "ready_issue": ready_issue,
        "unreachable": _lost_list(snapshot),
    }
    if board_lost:
        return "unreachable", _lost_reason(snapshot), data
    return "refused", "no_such_issue", data


def _next_data(snapshot: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The pick, its reason, and every other open issue counted once (CLI-R21)."""
    all_issues = _effective_issues(snapshot)
    issues = board.open_issues(all_issues)
    ready = board.in_states(issues, ("ready",))
    picked = _pick_of(issues)
    why_kind = board.why_kind(picked, ready)
    loop = snapshot.get("loop") or {}
    data: dict[str, Any] = {
        "schema": "dev-org.next.v1",
        "project": snapshot.get("project") or _PROJECT,
        "read_at": _iso(now),
        "pick": picked.get("issue") if picked else None,
        "pick_issue": board.pick_issue(picked),
        "why": board.why_text(picked, why_kind),
        "why_kind": why_kind,
        "ready_count": len(ready),
        "tied_count": board.tied_count(picked, ready),
        "when": board.next_when(loop.get("state")),
        "by_cause": board.by_cause(issues, all_issues),
        "counts": board.next_counts(issues, ready, picked),
        "loop": loop,
        "unreachable": _lost_list(snapshot),
    }
    if "board" in _lost_names(snapshot):
        _mask_board_next(data)
    return data


def _mask_board_next(data: dict[str, Any]) -> None:
    """Null the pick and the counts only the board knows, when it is lost (VOICE-R13).

    Readiness hangs on dependencies, the pick on priority, a check on its
    pull request and a need on its kind, and the board alone knows each;
    the status answer masks the same counts.
    """
    data.update(pick=None, pick_issue=None, why=None, why_kind=None, ready_count=None, tied_count=None)
    data["counts"].update(dict.fromkeys(("checking", "ready", "waiting", "needs_you")))


def _needs_item(snapshot: dict[str, Any], issue: dict[str, Any] | None, now: datetime) -> dict[str, Any]:
    """One needs-you item with how to answer it (VOICE-R15)."""
    loop = snapshot.get("loop") or {}
    if issue is None:
        return {
            "issue": None,
            "short_name": None,
            "title": None,
            "kind": "stopped",
            "asks": loop.get("needs_asks"),
            "since": loop.get("since"),
            "by_voice": False,
            "read_first": None,
            "answer_with": "dev-org start",
            "criteria_met": None,
            "criteria_total": None,
            "needs": {
                "kind": "stopped",
                "asks": loop.get("needs_asks"),
                "since": loop.get("since"),
                "by_voice": False,
                "read_first": None,
                "answer_with": "dev-org start",
            },
        }
    needs = issue.get("needs") or {}
    item = {
        "issue": issue.get("issue"),
        "short_name": issue.get("short_name"),
        "title": issue.get("title"),
        "kind": needs.get("kind"),
        "asks": needs.get("asks"),
        "since": needs.get("since"),
        "by_voice": bool(needs.get("by_voice")),
        "read_first": needs.get("read_first"),
        "answer_with": needs.get("answer_with"),
        "criteria_met": issue.get("criteria_met"),
        "criteria_total": issue.get("criteria_total"),
        "needs": dict(needs),
    }
    del now
    return item


def _needs_items(snapshot: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    """Every needs-you item, oldest first, a paused loop last."""
    issues = [issue for issue in _effective_issues(snapshot) if issue.get("state") != "epic"]
    items = [_needs_item(snapshot, issue, now) for issue in _sorted_needs_issues(issues)]
    if (snapshot.get("loop") or {}).get("needs_operator"):
        items.append(_needs_item(snapshot, None, now))
    return items


def _whats_new_groups(
    snapshot: dict[str, Any], since: datetime, until: datetime
) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    """The events since the mark, each issue told once in its first group."""
    events = [
        event
        for event in snapshot.get("events") or []
        if since < (parse_time(event.get("at")) or since) <= until
    ]
    assigned = _first_group_events(events)
    items = [
        {"issue": number, "group": group, "at": event.get("at")}
        for number, (group, event) in sorted(assigned.items(), key=lambda pair: str(pair[1][1].get("at")))
    ]
    groups: dict[str, list[Any]] = {group: [] for group in GROUP_PRIORITY}
    for item in items:
        groups[str(item["group"])].append(item["issue"])
    return groups, items, _loop_changes(events)


def _first_group_events(events: list[dict[str, Any]]) -> dict[int, tuple[str, dict[str, Any]]]:
    """Each issue's first event in the highest group, so an issue is told once."""
    assigned: dict[int, tuple[str, dict[str, Any]]] = {}
    for group in GROUP_PRIORITY:
        for event in events:
            number = event.get("issue")
            if event.get("group") == group and isinstance(number, int) and number not in assigned:
                assigned[number] = (group, event)
    return assigned


def _loop_changes(events: list[dict[str, Any]]) -> list[str]:
    """The names of the loop's own changes among the events."""
    return [str(event.get("name")) for event in events if event.get("group") == "loop" and event.get("name")]


def _recap_bounds(period: str, now: datetime) -> tuple[datetime, datetime]:
    """The bounds of a recap period in story-local time, in UTC."""
    local_now = now.astimezone(LOCAL_ZONE)
    today_midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "yesterday":
        start = today_midnight - timedelta(days=1)
        return start.astimezone(UTC), today_midnight.astimezone(UTC)
    if period == "night":
        if local_now.hour >= _NIGHT_START_HOUR:
            start = local_now.replace(hour=_NIGHT_START_HOUR, minute=0, second=0, microsecond=0)
        else:
            start = (today_midnight - timedelta(days=1)).replace(
                hour=_NIGHT_START_HOUR, minute=0, second=0, microsecond=0
            )
        end = start + timedelta(hours=9)
        return start.astimezone(UTC), min(end.astimezone(UTC), now.astimezone(UTC))
    return today_midnight.astimezone(UTC), now.astimezone(UTC)


def _timeout_data(tool: str, snapshot: dict[str, Any], now: datetime, args: dict[str, Any]) -> dict[str, Any]:
    """The null fields of a tool when no source answered in time."""
    base: dict[str, Any] = {"unreachable": _lost_list(snapshot), "read_at": _iso(now)}
    builder = _TIMEOUT_BUILDERS.get(tool, _timeout_recap)
    return {**base, **builder(snapshot, now, args)}


def _timeout_status(snapshot: dict[str, Any], now: datetime, args: dict[str, Any]) -> dict[str, Any]:
    """The null fields of the status tool."""
    del args
    return {
        "schema": "dev-org.status.v1",
        "project": snapshot.get("project") or _PROJECT,
        "needs_you_count": None,
        "count_is_complete": False,
        "open_count": None,
        "loop": {"state": None, "since": None, "why": None, "cause_spoken": None, "cause_detail": None},
        "sources": _source_objects(snapshot, now),
        "running": {"count": None, "limit": 2, "issues": []},
        "checking": {"count": None, "issues": []},
        "next": {"ready": None, "waiting": None, "pick": None, "issues": []},
        "today": {"merged": None, "failed": None, "partial": None, "issues": []},
        "needs_you": {"count": None, "issues": []},
        "needs_items": [],
        "waiting_for_loop": [],
        "was_running": [],
    }


def _timeout_delivery(snapshot: dict[str, Any], now: datetime, args: dict[str, Any]) -> dict[str, Any]:
    """The null fields of the delivery tool."""
    del snapshot, now
    return {"issue": parse_issue(args.get("issue")), "exists": False, "ready_issue": None}


def _timeout_next(snapshot: dict[str, Any], now: datetime, args: dict[str, Any]) -> dict[str, Any]:
    """The null fields of the next tool."""
    del snapshot, now, args
    return {
        "schema": "dev-org.next.v1",
        "pick": None,
        "pick_issue": None,
        "why_kind": None,
        "ready_count": None,
        "tied_count": None,
        "counts": dict.fromkeys(("running", "checking", "ready", "waiting", "failed", "needs_you")),
        "loop": {"state": None},
        "by_cause": {"in_flight": [], "waiting": [], "needs_you": [], "epic": []},
    }


def _timeout_needs_me(snapshot: dict[str, Any], now: datetime, args: dict[str, Any]) -> dict[str, Any]:
    """The null fields of the needs-me tool, keeping the issue it asked about."""
    del snapshot, now
    return {
        "issue": parse_issue(args.get("issue")) if args.get("issue") is not None else None,
        "count": None,
        "items": [],
    }


def _timeout_whats_new(snapshot: dict[str, Any], now: datetime, args: dict[str, Any]) -> dict[str, Any]:
    """The null fields of the whats-new tool, as a first call would cover."""
    del snapshot, args
    return {
        "since": _iso(now - FIRST_COVERAGE),
        "until": _iso(now),
        "first_call": True,
        "count": None,
        "groups": {group: [] for group in GROUP_PRIORITY},
        "items": [],
        "loop_changes": [],
        "needs_you_count": None,
        "needs_items": [],
        "short_names": {},
        "titles": {},
        "loop": {"state": None},
        "running_count": None,
    }


def _timeout_recap(snapshot: dict[str, Any], now: datetime, args: dict[str, Any]) -> dict[str, Any]:
    """The null fields of the recap tool, over the period it asked for."""
    del snapshot
    period = args.get("period") if isinstance(args.get("period"), str) else "today"
    start, end = _recap_bounds(period if period in ("today", "night", "yesterday") else "today", now)
    return {
        "period": period,
        "from": _iso(start),
        "to": _iso(end),
        "worked_on": None,
        "worked_on_details": [],
        "by_state": {},
        "failed": [],
        "done_details": [],
        "loop_ran": None,
        "needs_you_count": None,
        "needs_items": [],
        "ready_count": None,
        "short_names": {},
        "loop": {"state": None},
    }


_TIMEOUT_BUILDERS = {
    "devorg_status": _timeout_status,
    "devorg_delivery": _timeout_delivery,
    "devorg_next": _timeout_next,
    "devorg_needs_me": _timeout_needs_me,
    "devorg_whats_new": _timeout_whats_new,
}
