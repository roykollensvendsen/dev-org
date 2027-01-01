"""The records a look tool reads, and what a lost source masks (VOICE-R13, VOICE-R29).

A snapshot is the board, the log, the loop and the sources of one
records folder, with one named variant laid over them. A source that
cannot be read is masked here, before any answer is shaped: what only
that source knows becomes ``None``. :mod:`dev_org.entries.voice.look.data`
shapes the answers from what this module reads.
"""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from dev_org.entries.voice.look.limits import read_within
from dev_org.entries.voice.say import parse_time

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: The story's local time. Period boundaries are local (VOICE-R24 recap).
LOCAL_ZONE = ZoneInfo("Europe/Oslo")
#: Sources in the order a lost one is named (VOICE-R29).
SOURCE_ORDER = ("log", "board", "engine")
#: The groups of ``devorg_whats_new``, in the order an issue is told once (VOICE-R24).
GROUP_PRIORITY = ("needs_you", "failed", "retried", "done", "opened", "started")
#: What the first whats-new call of a client covers.
FIRST_COVERAGE = timedelta(hours=24)

_PROJECT = "example/shop"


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


def _read_board_and_log(
    fixture_dir: Path, limit: float | None
) -> tuple[dict[str, Any], dict[str, Any], set[str]]:
    """The board and the log, read at once within the limit, and the sources that were late.

    A late source reads as empty here; the caller marks it lost, so
    what only it knows becomes ``None`` (VOICE-R29).
    """
    defaults: dict[str, dict[str, Any]] = {
        "board": {"project": _PROJECT, "issues": []},
        "log": {"events": []},
    }

    def reader(name: str) -> Callable[[], dict[str, Any]]:
        return lambda: _read_json(fixture_dir / f"{name}.json", defaults[name])

    if limit is None:
        return reader("board")(), reader("log")(), set()
    values, late = read_within({name: reader(name) for name in defaults}, limit)
    board = values.get("board", copy.deepcopy(defaults["board"]))
    log = values.get("log", copy.deepcopy(defaults["log"]))
    return board, log, late


def _mark_late(snapshot: dict[str, Any], late: set[str]) -> None:
    """Count each source that did not answer in time as lost (VOICE-R29)."""
    for name in SOURCE_ORDER:
        if name in late:
            snapshot["sources"][name] = {
                "state": "unreachable",
                "since": None,
                "why": "timeout",
                "why_spoken": "it did not answer in time",
            }


def load_snapshot(
    fixture_dir: Path, variant: str | None = None, *, limit: float | None = None
) -> dict[str, Any]:
    """The records of one folder, with one named variant laid over them.

    A variant replaces the clock, merges the loop and the sources,
    replaces or patches issues by number, replaces the events or
    appends to them. Nothing outside the folder is read. With a
    ``limit`` in seconds, the board and the log are given up when they
    take longer, and count as lost.
    """
    clock_path = fixture_dir / "clock.txt"
    now = parse_time(clock_path.read_text().strip()) if clock_path.exists() else None
    if now is None:
        now = datetime.now(UTC)
    board, log, late = _read_board_and_log(fixture_dir, limit)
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
    _mark_late(snapshot, late)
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

    The log alone knows when an attempt started, how many attempts
    failed, its signs of life, its commits and what was asked; the board alone knows titles, short
    names, priority, dependencies and pull requests; the engine alone
    knows whether a session is alive now (CLI-R18).
    """
    lost = {item["source"] for item in _lost_list(snapshot)}
    issues = copy.deepcopy(snapshot.get("issues") or [])
    for issue in issues:
        if "log" in lost:
            issue["attempt"] = None
            issue["failed_attempts"] = None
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
