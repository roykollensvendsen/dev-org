"""The six look tools: answers from dev-org's own records (VOICE-R1).

A look tool reads the records a snapshot holds — the board, the log and
the loop — and shapes them into the fields its answer carries. It
changes nothing. A source that cannot be read is masked before the
shaping: what only that source knows becomes ``null`` in its fields,
the other sources still answer, and with every source silent the tool
answers ``timeout`` (VOICE-R13, VOICE-R29).

``devorg_whats_new`` keeps its mark for the one voice client in the
state directory it is given. The mark moves only after an ``ok`` or a
``nothing`` answer; a call within 60 seconds gets the same answer
again; the first call covers 24 hours (VOICE-R24).
"""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from dev_org.voice.news import NewsStore, news_item
from dev_org.voice.say import parse_time

if TYPE_CHECKING:
    from pathlib import Path

#: The story's local time. Period boundaries are local (VOICE-R24 recap).
LOCAL_ZONE = ZoneInfo("Europe/Oslo")
#: Sources in the order a lost one is named (VOICE-R29).
SOURCE_ORDER = ("log", "board", "engine")
#: The groups of ``devorg_whats_new``, in the order an issue is told once (VOICE-R24).
GROUP_PRIORITY = ("needs_you", "failed", "retried", "done", "opened", "started")
#: How long a whats-new answer repeats itself word for word.
REPEAT_WINDOW = timedelta(seconds=60)
#: What the first whats-new call of a client covers.
FIRST_COVERAGE = timedelta(hours=24)

_PROJECT = "example/shop"
_MINUTE_SECONDS = 60
_HOUR_SECONDS = 60 * _MINUTE_SECONDS
_NIGHT_START_HOUR = 22


# --------------------------------------------------------------------------
# Reading the records
# --------------------------------------------------------------------------


def _iso(moment: datetime | None) -> str | None:
    """An ISO 8601 time in UTC, or None."""
    if moment is None:
        return None
    return moment.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """A record with a variant's changes laid over it, field by field."""
    merged = copy.deepcopy(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _read_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    """One record file, or the default when the folder holds none."""
    if not path.exists():
        return copy.deepcopy(default)
    loaded = json.loads(path.read_text())
    return loaded if isinstance(loaded, dict) else copy.deepcopy(default)


def load_snapshot(fixture_dir: Path, variant: str | None = None) -> dict[str, Any]:
    """The records of one folder, with one named variant laid over them.

    A variant replaces the clock, merges the loop and the sources,
    replaces or patches issues by number, replaces the events or
    appends to them. Nothing outside the folder is read.
    """
    clock_path = fixture_dir / "clock.txt"
    now = parse_time(clock_path.read_text().strip()) if clock_path.exists() else None
    if now is None:
        now = datetime.now(UTC)
    board = _read_json(fixture_dir / "board.json", {"project": _PROJECT, "issues": []})
    log = _read_json(fixture_dir / "log.json", {"events": []})
    loop = _read_json(
        fixture_dir / "loop.json",
        {"state": "running", "since": None, "at": None, "needs_operator": False},
    )
    sources = _read_json(
        fixture_dir / "sources.json",
        {name: {"state": "ok", "since": None, "why": None, "why_spoken": None} for name in SOURCE_ORDER},
    )
    snapshot: dict[str, Any] = {
        "project": board.get("project") or _PROJECT,
        "now": _iso(now),
        "issues": board.get("issues") or [],
        "events": log.get("events") or [],
        "loop": loop,
        "sources": sources,
    }
    if variant:
        _apply_variant(snapshot, fixture_dir, variant)
    return snapshot


def _apply_variant(snapshot: dict[str, Any], fixture_dir: Path, variant: str) -> None:
    """Lay one named variant over the base records, in place."""
    variant_path = fixture_dir / "variants" / f"{variant}.json"
    if not variant_path.exists():
        msg = f"no such variant: {variant}"
        raise ValueError(msg)
    change = _read_json(variant_path, {})
    if change.get("now"):
        snapshot["now"] = change["now"]
    if isinstance(change.get("loop"), dict):
        snapshot["loop"] = _deep_merge(snapshot["loop"], change["loop"])
    if isinstance(change.get("sources"), dict):
        snapshot["sources"] = _deep_merge(snapshot["sources"], change["sources"])
    if isinstance(change.get("issues"), list):
        snapshot["issues"] = change["issues"]
    if isinstance(change.get("events"), list):
        snapshot["events"] = change["events"]
    _patch_issues(snapshot, change.get("issue_patches"))
    _append_events(snapshot, change.get("events_append"))


def _patch_issues(snapshot: dict[str, Any], patches: object) -> None:
    """Patch issues by number with a variant's changes, in place."""
    if not isinstance(patches, dict):
        return
    for issue in snapshot["issues"]:
        patch = patches.get(str(issue.get("issue")))
        if isinstance(patch, dict):
            issue.update(_deep_merge(issue, patch))


def _append_events(snapshot: dict[str, Any], appended: object) -> None:
    """Append a variant's events to the log, in time order."""
    if isinstance(appended, list) and appended:
        snapshot["events"] = sorted([*snapshot["events"], *appended], key=lambda event: str(event.get("at")))


def _lost_list(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """The sources that cannot be read, each named with its age and cause."""
    lost: list[dict[str, Any]] = []
    sources = snapshot.get("sources") or {}
    for name in SOURCE_ORDER:
        source = sources.get(name) or {}
        if source.get("state") == "unreachable":
            lost.append(
                {
                    "source": name,
                    "since": source.get("since"),
                    "why": source.get("why"),
                    "why_spoken": source.get("why_spoken"),
                }
            )
    return lost


def _lost_reason(snapshot: dict[str, Any]) -> str | None:
    """The first lost source by the fixed order, or None when all answer."""
    lost = _lost_list(snapshot)
    return str(lost[0]["source"]) if lost else None


def _all_lost(snapshot: dict[str, Any]) -> bool:
    """Whether every source is silent, which answers as ``timeout``."""
    sources = snapshot.get("sources") or {}
    return all((sources.get(name) or {}).get("state") == "unreachable" for name in SOURCE_ORDER)


def _effective_issues(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """The board's issues with what a lost source knows masked out.

    The log alone knows when an attempt started, its signs of life, its
    commits and what was asked; the board alone knows titles, short
    names, priority, dependencies and pull requests; the engine alone
    knows whether a session is alive now (CLI-R18).
    """
    lost = {item["source"] for item in _lost_list(snapshot)}
    issues = copy.deepcopy(snapshot.get("issues") or [])
    for issue in issues:
        if "log" in lost:
            issue["attempt"] = None
            issue["seen_at"] = None
            issue["seen_text"] = None
            issue["commits"] = {"count": None, "newest_at": None, "newest_subject": None, "newest_files": 0}
            needs = issue.get("needs")
            if isinstance(needs, dict):
                needs["since"] = None
        if "board" in lost:
            issue["title"] = None
            issue["short_name"] = None
            issue["priority"] = None
            issue["waits_for"] = []
            issue["waiting_reason"] = None
            issue["pr"] = None
            needs = issue.get("needs")
            if isinstance(needs, dict):
                needs["kind"] = None
        if "engine" in lost and issue.get("state") in ("running", "quiet"):
            issue["_engine_unknown"] = True
    return issues


def _by_number(issues: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """The issues by their number."""
    return {int(issue["issue"]): issue for issue in issues if isinstance(issue.get("issue"), int)}


def _cli_age(seconds: float) -> str:
    """An age with one short unit, as the command line writes it."""
    whole = max(int(seconds), 0)
    if whole < _MINUTE_SECONDS:
        return f"{whole}s"
    if whole < _HOUR_SECONDS:
        return f"{whole // _MINUTE_SECONDS}m"
    return f"{whole // _HOUR_SECONDS}h"


def _cli_duration(seconds: float) -> str:
    """A duration with its two largest units, the second in two digits."""
    whole = max(int(seconds), 0)
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def _local_clock(value: object) -> str:
    """A clock time in the story's local zone, for a data field."""
    moment = parse_time(value)
    return moment.astimezone(LOCAL_ZONE).strftime("%H:%M") if moment else "unknown"


def _line_running(issue: dict[str, Any], now: datetime, picked: int | None) -> str:
    """Line two of a running issue."""
    del picked
    since = parse_time(issue.get("since"))
    if since is None:
        return "running, seen unknown"
    seen = parse_time(issue.get("seen_at"))
    seen_text = f", seen {_cli_age((now - seen).total_seconds())} ago" if seen else ", seen unknown"
    return f"running {_cli_duration((now - since).total_seconds())} of 30m{seen_text}"


def _line_quiet(issue: dict[str, Any], now: datetime, picked: int | None) -> str:
    """Line two of a quiet issue."""
    del picked
    seen = parse_time(issue.get("seen_at"))
    waited = _cli_duration((now - seen).total_seconds()) if seen else "unknown"
    since = parse_time(issue.get("since"))
    run = _cli_duration((now - since).total_seconds()) if since else "unknown"
    return f"quiet {waited}, running {run} of 30m"


def _line_checking(issue: dict[str, Any], now: datetime, picked: int | None) -> str:
    """Line two of a checking issue."""
    del picked
    pr = issue.get("pr") or {}
    if not isinstance(pr, dict):
        return "checking"
    opened = parse_time(pr.get("opened_at"))
    waited = _cli_duration((now - opened).total_seconds()) if opened else "unknown"
    return f"checking {waited}: PR #{pr.get('number')}"


def _line_ready(issue: dict[str, Any], now: datetime, picked: int | None) -> str:
    """Line two of a ready issue."""
    del now
    band = f", priority {issue.get('priority')}" if issue.get("priority") is not None else ""
    tail = ", next to be picked" if picked == issue.get("issue") else ""
    return f"ready{band}{tail}"


def _line_waiting(issue: dict[str, Any], now: datetime, picked: int | None) -> str:
    """Line two of a waiting issue."""
    del now, picked
    waits = issue.get("waits_for") or []
    if waits:
        return f"waiting for #{waits[0]} to merge"
    if issue.get("waiting_reason") == "loop":
        return "waiting for the loop to start again"
    if issue.get("waiting_reason") == "to_be_marked_ready":
        return "waiting to be marked ready"
    return "waiting"


def _line_done(issue: dict[str, Any], now: datetime, picked: int | None) -> str:
    """Line two of a done issue."""
    del now, picked
    pr = issue.get("pr") or {}
    merged = pr.get("merged_at") if isinstance(pr, dict) else None
    number = pr.get("number") if isinstance(pr, dict) else None
    return f"done: PR #{number} merged at {_local_clock(merged)}"


def _line_partial(issue: dict[str, Any], now: datetime, picked: int | None) -> str:
    """Line two of a partial issue."""
    del issue, now, picked
    return "partial: must be split"


def _line_failed(issue: dict[str, Any], now: datetime, picked: int | None) -> str:
    """Line two of a failed issue."""
    del picked
    since = parse_time(issue.get("since"))
    waited = _cli_age((now - since).total_seconds()) if since else "unknown"
    return f"failed {waited} ago: checks failed"


def _line_needs(issue: dict[str, Any], now: datetime, picked: int | None) -> str:
    """Line two of an issue that needs the operator."""
    del picked
    needs = issue.get("needs") or {}
    if needs.get("kind") == "split":
        return "partial since yesterday: must be split"
    if needs.get("kind") != "question":
        return "needs you"
    since = parse_time(needs.get("since"))
    waited = _cli_age((now - since).total_seconds()) if since else "unknown"
    return f"needs you: asked {waited} ago"


def _issue_line(issue: dict[str, Any], now: datetime, picked: int | None) -> str:
    """Line two of an issue, the fact that matters in its state (CLI-R10)."""
    builders = {
        "running": _line_running,
        "quiet": _line_quiet,
        "checking": _line_checking,
        "ready": _line_ready,
        "waiting": _line_waiting,
        "done": _line_done,
        "partial": _line_partial,
        "failed": _line_failed,
    }
    return builders.get(str(issue.get("state")), _line_needs)(issue, now, picked)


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


def _lost_names(snapshot: dict[str, Any]) -> set[str]:
    """The names of the sources that cannot be read."""
    return {str(item["source"]) for item in _lost_list(snapshot)}


def _pick_of(issues: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The ready issue the loop would pick: priority, then lowest number."""
    ready = [issue for issue in issues if issue.get("state") == "ready"]

    def key(issue: dict[str, Any]) -> tuple[int, int]:
        priority = issue.get("priority")
        return (priority if isinstance(priority, int) else 999, int(issue.get("issue") or 0))

    return min(ready, key=key) if ready else None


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


def parse_issue(value: object) -> int | None:
    """An issue number from a tool input: ``13``, ``"13"`` and ``"#13"`` are one."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        text = value.strip().removeprefix("#")
        return int(text) if text.isdigit() and int(text) > 0 else None
    return None


class WhatsNewStore:
    """The per-client mark of ``devorg_whats_new``, in the given state directory."""

    def __init__(self, state_dir: Path | None, last_asked: datetime | None = None) -> None:
        """Bind the store to its directory and a first mark, when one is given."""
        self.state_dir = state_dir
        self.last_asked = last_asked
        self.memory: dict[str, Any] | None = None

    def _path(self) -> Path | None:
        """The mark file, when a state directory was given."""
        return self.state_dir / "voice" / "whats-new.json" if self.state_dir else None

    def load(self) -> dict[str, Any]:
        """The stored mark and last answer, or the first mark when there is none."""
        path = self._path()
        if path is not None and path.exists():
            loaded = json.loads(path.read_text())
            if isinstance(loaded, dict):
                self.memory = loaded
                return loaded
        if self.memory is not None:
            return self.memory
        if self.last_asked is not None:
            return {"since": _iso(self.last_asked), "last_answer_at": None, "last_answer": None}
        return {"since": None, "last_answer_at": None, "last_answer": None}

    def save(self, mark: dict[str, Any]) -> None:
        """Keep a mark and its answer, in memory and in the state directory."""
        self.memory = mark
        path = self._path()
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(mark, indent=2) + "\n")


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


class LookService:
    """Answers the six look tools from the records, one call at a time."""

    def __init__(  # noqa: PLR0913 - the folder, its variant and clock, and the mark it keeps
        self,
        *,
        fixture_dir: Path,
        variant: str | None = None,
        clock: datetime | None = None,
        state_dir: Path | None = None,
        last_asked: datetime | None = None,
        simulated: bool = False,
    ) -> None:
        """Bind the service to its records folder, clock and state directory."""
        self.fixture_dir = fixture_dir
        self.variant = variant
        self.clock = clock
        self.simulated = simulated
        self.state_dir = state_dir
        self.store = WhatsNewStore(state_dir, last_asked)
        self._overlay: dict[str, Any] = self._load_overlay()

    def _overlay_path(self) -> Path | None:
        """Where steer effects are kept between starts, when known."""
        return self.state_dir / "voice" / "steer-effects.json" if self.state_dir else None

    def hand_news(self) -> dict[str, Any] | None:
        """The one news item a new need produced, or None when none began.

        This is the "new way for a plug-in to add to the bridge's news"
        (OD-VOICE-7): reading the records also sees whether something began
        to need the operator, and when it did, one item is handed out once,
        in the bridge's own time (VOICE-R23). It changes nothing about any
        look tool's answer; it is the side channel the bridge reads.
        """
        snapshot, now = self._snapshot()
        store = NewsStore(self.state_dir)
        return news_item(snapshot, store, now=now)

    def _load_overlay(self) -> dict[str, Any]:
        """The steer effects an earlier start left in the state directory."""
        path = self._overlay_path()
        if path is not None and path.exists():
            loaded = json.loads(path.read_text())
            if isinstance(loaded, dict):
                return loaded
        return {"issues": {}, "loop": None}

    def apply_steer_overlay(self, overlay: dict[str, Any]) -> None:
        """Lay steer effects over the records, in memory and on disk.

        A variant lays its changes over the base records on every
        read, so an effect a steer tool wrote to the base files alone
        would vanish under it. The overlay is applied last instead.
        """
        self._overlay = _deep_merge(self._overlay, overlay)
        path = self._overlay_path()
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self._overlay, indent=2) + "\n")

    def _apply_overlay(self, snapshot: dict[str, Any]) -> None:
        """One overlay's issue patches and loop, laid over a snapshot."""
        patches = self._overlay.get("issues")
        if isinstance(patches, dict):
            for issue in snapshot.get("issues") or []:
                patch = patches.get(str(issue.get("issue")))
                if isinstance(patch, dict):
                    issue.update(_deep_merge(issue, patch))
        loop_patch = self._overlay.get("loop")
        if isinstance(loop_patch, dict):
            snapshot["loop"] = _deep_merge(snapshot.get("loop") or {}, loop_patch)

    def records(self) -> tuple[dict[str, Any], datetime]:
        """The records as they stand, and the moment they are read."""
        return self._snapshot()

    def _snapshot(self) -> tuple[dict[str, Any], datetime]:
        """The records as they stand, and the moment they are read."""
        snapshot = load_snapshot(self.fixture_dir, self.variant)
        self._apply_overlay(snapshot)
        now = self.clock or parse_time(snapshot.get("now")) or datetime.now(UTC)
        return snapshot, now

    def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """One look answer without its ``say``: fields, outcome and reason."""
        if tool == "devorg_whats_new":
            cached = self._whats_new_cached()
            if cached is not None:
                return cached
        snapshot, now = self._snapshot()
        lost_reason = _lost_reason(snapshot)
        sources = {
            name: str((snapshot.get("sources") or {}).get(name, {}).get("state") or "ok")
            for name in SOURCE_ORDER
        }
        unreachable_since = None
        losses: list[datetime] = [
            moment for item in _lost_list(snapshot) if (moment := parse_time(item.get("since"))) is not None
        ]
        if losses:
            unreachable_since = _iso(min(losses))
        outcome: str
        reason: str | None
        if _all_lost(snapshot) and tool in (
            "devorg_status",
            "devorg_whats_new",
            "devorg_needs_me",
            "devorg_delivery",
            "devorg_next",
            "devorg_recap",
        ):
            outcome, reason, data = "unreachable", "timeout", _timeout_data(tool, snapshot, now, args)
        else:
            outcome, reason, data = self._dispatch(tool, snapshot, now, args)
            if lost_reason and outcome not in ("refused", "bad_input"):
                outcome, reason = "unreachable", lost_reason
        answer: dict[str, Any] = {
            "schema": "dev-org.voice.v1",
            "tool": tool,
            "outcome": outcome,
            "reason": reason,
            "simulated": self.simulated,
            "read_at": _iso(now),
            "sources": sources,
            "unreachable_since": unreachable_since,
            "data": data,
        }
        if tool == "devorg_whats_new" and outcome in ("ok", "nothing"):
            self.store.save(
                {
                    "since": data.get("until"),
                    "last_answer_at": _iso(now),
                    "last_answer": copy.deepcopy(answer),
                }
            )
        return answer

    def _whats_new_cached(self) -> dict[str, Any] | None:
        """The same answer again, when asked within 60 seconds of the last."""
        snapshot_now = self.clock
        if snapshot_now is None:
            try:
                snapshot_now = parse_time(load_snapshot(self.fixture_dir, self.variant).get("now"))
            except OSError, ValueError:
                return None
        if snapshot_now is None:
            return None
        mark = self.store.load()
        answered_at = parse_time(mark.get("last_answer_at"))
        last = mark.get("last_answer")
        if answered_at is None or not isinstance(last, dict):
            return None
        if timedelta(0) <= snapshot_now - answered_at < REPEAT_WINDOW:
            return copy.deepcopy(last)
        return None

    def _dispatch(
        self, tool: str, snapshot: dict[str, Any], now: datetime, args: dict[str, Any]
    ) -> tuple[str, str | None, dict[str, Any]]:
        """The look tool each call names, with its outcome and fields."""
        if tool == "devorg_status":
            return "ok", None, _status_data(snapshot, now)
        if tool == "devorg_delivery":
            return self._delivery(snapshot, now, args)
        if tool == "devorg_next":
            data = _next_data(snapshot, now)
            return ("nothing", None, data) if data["pick"] is None else ("ok", None, data)
        if tool == "devorg_needs_me":
            return self._needs_me(snapshot, now, args)
        if tool == "devorg_whats_new":
            return self._whats_new(snapshot, now)
        return self._recap(snapshot, now, args)

    def _delivery(
        self, snapshot: dict[str, Any], now: datetime, args: dict[str, Any]
    ) -> tuple[str, str | None, dict[str, Any]]:
        """Progress of one issue, seen against checked."""
        number = parse_issue(args.get("issue"))
        if number is None:
            return (
                "bad_input",
                "bad_input",
                {"issue": args.get("issue"), "exists": False, "ready_issue": None},
            )
        return _delivery_data(snapshot, now, number)

    def _needs_me(
        self, snapshot: dict[str, Any], now: datetime, args: dict[str, Any]
    ) -> tuple[str, str | None, dict[str, Any]]:
        """What waits, counted and kinded, oldest first (VOICE-R15)."""
        raw = args.get("issue")
        if raw is not None:
            number = parse_issue(raw)
            if number is None:
                return "bad_input", "bad_input", {"issue": raw, "count": None, "items": []}
            issues = _effective_issues(snapshot)
            found = _by_number(issues).get(number)
            picked = _pick_of([issue for issue in issues if issue.get("state") != "epic"])
            ready_issue = (
                {
                    "issue": picked.get("issue"),
                    "short_name": picked.get("short_name"),
                    "title": picked.get("title"),
                }
                if picked
                else None
            )
            if found is None:
                return (
                    "refused",
                    "no_such_issue",
                    {
                        "issue": number,
                        "exists": False,
                        "count": 0,
                        "items": [],
                        "ready_issue": ready_issue,
                        "unreachable": _lost_list(snapshot),
                    },
                )
            items = [item for item in _needs_items(snapshot, now) if item.get("issue") == number]
            data: dict[str, Any] = {
                "issue": number,
                "exists": True,
                "count": len(items),
                "items": items,
                "issue_object": _issue_object(snapshot, found, now),
                "ready_issue": ready_issue,
                "unreachable": _lost_list(snapshot),
            }
            return ("nothing", None, data) if not items else ("ok", None, data)
        items = _needs_items(snapshot, now)
        if "board" in _lost_names(snapshot):
            count: int | None = None
        else:
            count = len(items)
        data = {
            "issue": None,
            "exists": True,
            "count": count,
            "items": items,
            "unreachable": _lost_list(snapshot),
        }
        return ("nothing", None, data) if count == 0 else ("ok", None, data)

    def _whats_new(self, snapshot: dict[str, Any], now: datetime) -> tuple[str, str | None, dict[str, Any]]:
        """What is new since this client last asked (VOICE-R24)."""
        mark = self.store.load()
        first_call = mark.get("since") is None
        since = parse_time(mark.get("since")) or (now - FIRST_COVERAGE)
        issues = [issue for issue in _effective_issues(snapshot) if issue.get("state") != "epic"]
        lost = _lost_names(snapshot)
        if lost:
            return (
                "unreachable",
                _lost_reason(snapshot),
                {
                    "since": _iso(since),
                    "until": _iso(now),
                    "first_call": first_call,
                    "count": None,
                    "groups": {group: [] for group in GROUP_PRIORITY},
                    "items": [],
                    "loop_changes": [],
                    "needs_you_count": None if "board" in lost else _needs_count(snapshot, issues),
                    "needs_items": [
                        {
                            "issue": issue.get("issue"),
                            "short_name": issue.get("short_name"),
                            "title": issue.get("title"),
                        }
                        for issue in issues
                        if isinstance(issue.get("needs"), dict)
                    ],
                    "short_names": {},
                    "titles": {},
                    "loop": snapshot.get("loop") or {},
                    "running_count": sum(1 for issue in issues if issue.get("state") in ("running", "quiet")),
                    "unreachable": _lost_list(snapshot),
                },
            )
        groups, items, loop_changes = _whats_new_groups(snapshot, since, now)
        by_number = _by_number(_effective_issues(snapshot))
        short_names: dict[str, Any] = {}
        titles: dict[str, Any] = {}
        for item in items:
            issue = by_number.get(int(item["issue"]))
            if issue:
                short_names[str(item["issue"])] = issue.get("short_name")
                titles[str(item["issue"])] = issue.get("title")
        needs_items = [
            {"issue": issue.get("issue"), "short_name": issue.get("short_name"), "title": issue.get("title")}
            for issue in _sorted_needs_issues(issues)
        ]
        count = len(items) + len(loop_changes)
        data = {
            "since": _iso(since),
            "until": _iso(now),
            "first_call": first_call,
            "count": count,
            "groups": groups,
            "items": items,
            "loop_changes": loop_changes,
            "needs_you_count": _needs_count(snapshot, issues),
            "needs_items": needs_items,
            "short_names": short_names,
            "titles": titles,
            "loop": snapshot.get("loop") or {},
            "running_count": sum(1 for issue in issues if issue.get("state") in ("running", "quiet")),
            "unreachable": [],
        }
        return ("nothing", None, data) if count == 0 else ("ok", None, data)

    def _recap(
        self, snapshot: dict[str, Any], now: datetime, args: dict[str, Any]
    ) -> tuple[str, str | None, dict[str, Any]]:
        """A day, a night or yesterday: what was worked on, by state."""
        raw = args.get("period")
        period = "today" if raw is None else raw
        if period not in ("today", "night", "yesterday"):
            return (
                "bad_input",
                "bad_input",
                {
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
                },
            )
        start, end = _recap_bounds(str(period), now)
        issues = [issue for issue in _effective_issues(snapshot) if issue.get("state") != "epic"]
        by_number = _by_number(_effective_issues(snapshot))
        worked: list[int] = []
        failed: list[int] = []
        for event in snapshot.get("events") or []:
            at = parse_time(event.get("at"))
            number = event.get("issue")
            if at is None or not (start <= at < end) or not isinstance(number, int):
                continue
            if (
                event.get("group") in ("started", "retried", "done", "opened", "failed", "needs_you")
                and number not in worked
            ):
                worked.append(number)
            if event.get("group") == "failed" and number not in failed:
                failed.append(number)
        worked.sort()
        failed.sort()
        details: list[dict[str, Any]] = []
        for number in worked:
            issue = by_number.get(number)
            if issue:
                object_ = _issue_object(snapshot, issue, now)
                details.append(
                    {
                        "issue": number,
                        "short_name": issue.get("short_name"),
                        "title": issue.get("title"),
                        "state": issue.get("state"),
                        "needs": _needs_object(issue),
                        "object": object_,
                    }
                )
        by_state: dict[str, int] = {}
        for detail in details:
            state = str(detail.get("state"))
            by_state[state] = by_state.get(state, 0) + 1
        loop_ran = any(
            start <= (parse_time(event.get("at")) or start) < end and event.get("group") == "loop"
            for event in snapshot.get("events") or []
        ) or (
            parse_time((snapshot.get("loop") or {}).get("since")) is not None
            and start <= (parse_time((snapshot.get("loop") or {}).get("since")) or start) < end
        )
        needs_items = [
            {
                "issue": issue.get("issue"),
                "short_name": issue.get("short_name"),
                "title": issue.get("title"),
                "kind": (issue.get("needs") or {}).get("kind"),
            }
            for issue in _sorted_needs_issues(issues)
        ]
        done_details = [
            {
                "issue": detail.get("issue"),
                "short_name": detail.get("short_name"),
                "title": detail.get("title"),
            }
            for detail in details
            if detail.get("state") == "done"
        ]
        data = {
            "period": period,
            "from": _iso(start),
            "to": _iso(end),
            "worked_on": worked,
            "worked_on_details": details,
            "by_state": by_state,
            "failed": failed,
            "done_details": done_details,
            "loop_ran": loop_ran,
            "needs_you_count": _needs_count(snapshot, issues),
            "needs_items": needs_items,
            "ready_count": sum(1 for issue in issues if issue.get("state") == "ready"),
            "short_names": {str(detail.get("issue")): detail.get("short_name") for detail in details},
            "loop": snapshot.get("loop") or {},
            "unreachable": _lost_list(snapshot),
        }
        return ("nothing", None, data) if not worked else ("ok", None, data)


__all__ = [
    "FIRST_COVERAGE",
    "GROUP_PRIORITY",
    "LOCAL_ZONE",
    "REPEAT_WINDOW",
    "LookService",
    "WhatsNewStore",
    "load_snapshot",
    "parse_issue",
]
