"""The snapshot data builders: the fields each look tool answers with (VOICE-R1).

Each builder takes a snapshot that :mod:`dev_org.voice.look.records` read
and masked, and shapes the object one look tool carries: status, one
delivery, the next pick, what needs the operator, what is new, a recap,
and the null fields of an answer no source gave in time. Nothing here
reads a file or changes a record; :class:`dev_org.voice.look.service.LookService`
chooses the builder for each call.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from dev_org.voice.look.lines import _issue_line
from dev_org.voice.look.records import (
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
from dev_org.voice.say import parse_time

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


def _issue_object(
    snapshot: dict[str, Any],
    issue: dict[str, Any],
    now: datetime,
    *,
    picked: int | None = None,
) -> dict[str, Any]:
    """One issue as the status and show objects carry it: fourteen fields, plus its short name."""
    by_number = _by_number(_effective_issues(snapshot))
    waits = issue.get("waits_for") or []
    pr = issue.get("pr") or {}
    blocked = by_number.get(waits[0]) if waits else None
    reason = issue.get("waiting_reason")
    if issue.get("state") == "ready" and (snapshot.get("loop") or {}).get("state") == "stopped":
        reason = "loop_stopped"
    if issue.get("state") == "ready" and (snapshot.get("loop") or {}).get("state") == "lost":
        reason = "loop_lost"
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
        "pr": pr.get("number") if isinstance(pr, dict) and pr else None,
        "pr_detail": pr if isinstance(pr, dict) and pr else None,
        "waits_for": list(waits),
        "waits_details": (
            [
                {
                    "issue": blocked.get("issue"),
                    "short_name": blocked.get("short_name"),
                    "title": blocked.get("title"),
                }
            ]
            if blocked
            else []
        ),
        "reason": reason,
        "needs": _needs_object(issue),
        "task_id": f"t-GH-{issue.get('issue')}",
        "is_pick": picked is not None and picked == issue.get("issue"),
        "waiting_reason": issue.get("waiting_reason"),
        "criteria_met": issue.get("criteria_met"),
        "criteria_total": issue.get("criteria_total"),
    }


def _source_objects(snapshot: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The three sources as data objects, as CLI-E21 carries them."""
    objects: dict[str, Any] = {}
    sources = snapshot.get("sources") or {}
    for name in SOURCE_ORDER:
        source = sources.get(name) or {}
        state = source.get("state") or "ok"
        objects[name] = {
            "state": state,
            "read_at": _iso(now) if state == "ok" and "read_at" not in source else source.get("read_at"),
            "why": source.get("why"),
            "why_spoken": source.get("why_spoken"),
            "since": source.get("since") if state == "unreachable" else None,
        }
        if state == "stale" and not source.get("read_at") and source.get("since"):
            objects[name]["read_at"] = source.get("since")
    return objects


def _needs_entries(
    snapshot: dict[str, Any], issues: list[dict[str, Any]], now: datetime
) -> list[dict[str, Any]]:
    """Every item that waits on the operator, oldest first, a paused loop last."""
    waiting = [issue for issue in issues if isinstance(issue.get("needs"), dict)]
    waiting.sort(key=lambda issue: (parse_time(_needs_since(issue)) is None, str(_needs_since(issue))))
    entries = [_issue_object(snapshot, issue, now) for issue in waiting]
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


def _sorted_needs_issues(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The issues that need the operator, oldest first."""
    waiting = [issue for issue in issues if isinstance(issue.get("needs"), dict)]
    waiting.sort(key=lambda issue: (parse_time(_needs_since(issue)) is None, str(_needs_since(issue))))
    return waiting


def _status_data(snapshot: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The object of ``dev-org status --json``, masked where a source is lost."""
    lost = _lost_names(snapshot)
    issues = [issue for issue in _effective_issues(snapshot) if issue.get("state") != "epic"]
    picked_issue = _pick_of(issues)
    picked = picked_issue.get("issue") if picked_issue else None
    if "engine" in lost:
        running = [issue for issue in issues if issue.get("state") in ("running", "quiet")]
        running_objects: list[dict[str, Any]] = []
        running_count: int | None = None
    else:
        running = [issue for issue in issues if issue.get("state") in ("running", "quiet")]
        running.sort(key=lambda issue: (parse_time(issue.get("since")) is None, str(issue.get("since"))))
        running_objects = [_issue_object(snapshot, issue, now, picked=picked) for issue in running]
        running_count = len(running)
    checking = [issue for issue in issues if issue.get("state") == "checking"]
    following = [issue for issue in issues if issue.get("state") in ("ready", "waiting", "failed")]
    following.sort(
        key=lambda issue: (
            0 if issue.get("state") == "ready" else 1,
            issue.get("priority") if isinstance(issue.get("priority"), int) else 999,
            int(issue.get("issue") or 0),
        )
    )
    ready_issues = [issue for issue in following if issue.get("state") == "ready"]
    waiting_issues = [issue for issue in following if issue.get("state") != "ready"]
    midnight = now.astimezone(LOCAL_ZONE).replace(hour=0, minute=0, second=0, microsecond=0)
    today_done = [
        issue
        for issue in issues
        if issue.get("state") == "done"
        and (parse_time(issue.get("since")) or now) >= midnight.astimezone(UTC)
    ]
    needs_entries = _needs_entries(snapshot, issues, now)
    needs_count = _needs_count(snapshot, issues)
    loop = snapshot.get("loop") or {}
    log_lost = "log" in lost

    def _ended_today(issue: dict[str, Any]) -> bool:
        since = parse_time(issue.get("since"))
        return since is not None and since >= midnight.astimezone(UTC)

    today_failed = (
        None
        if log_lost
        else sum(1 for issue in issues if issue.get("state") == "failed" and _ended_today(issue))
    )
    today_partial = (
        None
        if log_lost
        else sum(1 for issue in issues if issue.get("state") == "partial" and _ended_today(issue))
    )
    return {
        "schema": "dev-org.status.v1",
        "project": snapshot.get("project") or _PROJECT,
        "read_at": _iso(now),
        "needs_you_count": needs_count,
        "count_is_complete": not lost,
        "open_count": len(issues) if "board" not in lost else None,
        "loop": {
            "state": loop.get("state"),
            "since": loop.get("at") or loop.get("since"),
            "why": loop.get("cause_detail"),
            "cause_spoken": loop.get("cause_spoken"),
            "cause_detail": loop.get("cause_detail"),
        },
        "sources": _source_objects(snapshot, now),
        "unreachable": _lost_list(snapshot),
        "running": {"count": running_count, "limit": 2, "issues": running_objects},
        "checking": {
            "count": None if "board" in lost else len(checking),
            "issues": [_issue_object(snapshot, issue, now, picked=picked) for issue in checking],
        },
        "next": {
            "ready": None if "board" in lost else len(ready_issues),
            "waiting": None if "board" in lost else len(waiting_issues),
            "pick": picked if "board" not in lost else None,
            "issues": [_issue_object(snapshot, issue, now, picked=picked) for issue in following],
        },
        "today": {
            "merged": None if "board" in lost else len(today_done),
            "failed": today_failed,
            "partial": today_partial,
            "issues": [_issue_object(snapshot, issue, now, picked=picked) for issue in today_done],
        },
        "needs_you": {"count": needs_count, "issues": needs_entries},
        "needs_items": [
            {"issue": entry.get("issue"), "short_name": entry.get("short_name"), "title": entry.get("title")}
            for entry in needs_entries
            if entry.get("issue") is not None
        ],
        "waiting_for_loop": [
            _issue_object(snapshot, issue, now, picked=picked)
            for issue in issues
            if issue.get("state") == "waiting" and issue.get("waiting_reason") == "loop"
        ],
        "was_running": [_issue_object(snapshot, issue, now, picked=picked) for issue in running]
        if loop.get("state") == "lost"
        else [],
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
        return (
            "refused",
            "no_such_issue",
            {
                "schema": "dev-org.issue.v1",
                "project": snapshot.get("project") or _PROJECT,
                "read_at": _iso(now),
                "issue": number,
                "exists": False,
                "ready_issue": ready_issue,
                "unreachable": _lost_list(snapshot),
            },
        )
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


def _next_data(snapshot: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The pick, its reason, and every other open issue counted once (CLI-R21)."""
    issues = [issue for issue in _effective_issues(snapshot) if issue.get("state") != "epic"]
    all_issues = _effective_issues(snapshot)
    epic = [issue.get("issue") for issue in all_issues if issue.get("state") == "epic"]
    ready = [issue for issue in issues if issue.get("state") == "ready"]
    picked = _pick_of(issues)
    why_kind: str | None = None
    tied = 0
    if picked is not None:
        priority = picked.get("priority")
        others = [issue for issue in ready if issue.get("issue") != picked.get("issue")]
        tied = sum(1 for issue in ready if issue.get("priority") == priority)
        if len(ready) == 1:
            why_kind = "only_ready"
        elif (
            others
            and isinstance(priority, int)
            and all(
                isinstance(issue.get("priority"), int) and priority < issue["priority"] for issue in others
            )
        ):
            why_kind = "highest_priority"
        else:
            why_kind = "lowest_number"
    loop_state = (snapshot.get("loop") or {}).get("state")
    counts = {
        "running": sum(1 for issue in issues if issue.get("state") in ("running", "quiet")),
        "checking": sum(1 for issue in issues if issue.get("state") == "checking"),
        "ready": max(len(ready) - (1 if picked else 0), 0),
        "waiting": sum(1 for issue in issues if issue.get("state") == "waiting"),
        "failed": sum(1 for issue in issues if issue.get("state") == "failed"),
        "needs_you": sum(1 for issue in issues if isinstance(issue.get("needs"), dict)),
    }
    if picked is not None and picked.get("state") == "ready":
        counts["ready"] = max(counts["ready"], 0)
    return {
        "schema": "dev-org.next.v1",
        "project": snapshot.get("project") or _PROJECT,
        "read_at": _iso(now),
        "pick": picked.get("issue") if picked else None,
        "pick_issue": (
            {
                "issue": picked.get("issue"),
                "short_name": picked.get("short_name"),
                "title": picked.get("title"),
                "priority": picked.get("priority"),
                "state": "ready",
            }
            if picked
            else None
        ),
        "why": (
            "the only ready issue"
            if why_kind == "only_ready"
            else (picked.get("issue") and f"priority {picked.get('priority')}")
            if picked
            else None
        ),
        "why_kind": why_kind,
        "ready_count": len(ready),
        "tied_count": tied,
        "when": "at the next look, within 60s" if loop_state == "running" else "when the loop starts again",
        "by_cause": {
            "in_flight": [
                issue.get("issue")
                for issue in issues
                if issue.get("state") in ("running", "quiet", "checking")
            ],
            "waiting": [issue.get("issue") for issue in issues if issue.get("state") == "waiting"],
            "needs_you": [issue.get("issue") for issue in issues if isinstance(issue.get("needs"), dict)],
            "epic": epic,
        },
        "counts": counts,
        "loop": snapshot.get("loop") or {},
        "unreachable": _lost_list(snapshot),
    }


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
    waiting = [issue for issue in issues if isinstance(issue.get("needs"), dict)]
    waiting.sort(key=lambda issue: (parse_time(_needs_since(issue)) is None, str(_needs_since(issue))))
    items = [_needs_item(snapshot, issue, now) for issue in waiting]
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
    assigned: dict[int, tuple[str, dict[str, Any]]] = {}
    for group in GROUP_PRIORITY:
        for event in events:
            number = event.get("issue")
            if event.get("group") == group and isinstance(number, int) and number not in assigned:
                assigned[number] = (group, event)
    items = [
        {"issue": number, "group": group, "at": event.get("at")}
        for number, (group, event) in sorted(assigned.items(), key=lambda pair: str(pair[1][1].get("at")))
    ]
    groups: dict[str, list[Any]] = {group: [] for group in GROUP_PRIORITY}
    for item in items:
        groups[str(item["group"])].append(item["issue"])
    loop_changes = [
        str(event.get("name")) for event in events if event.get("group") == "loop" and event.get("name")
    ]
    return groups, items, loop_changes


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
    if tool == "devorg_status":
        return {
            **base,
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
    if tool == "devorg_delivery":
        return {**base, "issue": parse_issue(args.get("issue")), "exists": False, "ready_issue": None}
    if tool == "devorg_next":
        return {
            **base,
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
    if tool == "devorg_needs_me":
        return {
            **base,
            "issue": parse_issue(args.get("issue")) if args.get("issue") is not None else None,
            "count": None,
            "items": [],
        }
    if tool == "devorg_whats_new":
        return {
            **base,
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
    period = args.get("period") if isinstance(args.get("period"), str) else "today"
    start, end = _recap_bounds(period if period in ("today", "night", "yesterday") else "today", now)
    return {
        **base,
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
