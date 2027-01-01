"""Line two of an issue: the one fact that matters in its state (CLI-R10).

The look tools carry the same short line the command line prints under
an issue, so a spoken answer and ``dev-org status`` agree word for word.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.entries.voice.look.records import LOCAL_ZONE
from dev_org.entries.voice.say import parse_time

if TYPE_CHECKING:
    from datetime import datetime

_MINUTE_SECONDS = 60
_HOUR_SECONDS = 60 * _MINUTE_SECONDS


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
