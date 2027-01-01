"""The hand-off between a restarting loop and the fresh loop beside it (t-GH-1098).

A restart used to park every free lane until the last delivery in flight
ended. Now the restarting loop names its in-flight issues in one small file
and finishes them itself, while a fresh loop on the new code fills the free
lanes. The fresh loop reads the file as issues a live session holds, so it
never takes one of them. Each entry names its draining process, so an entry
left by a loop that died is ignored rather than holding issues forever.

Main can advance again while an old loop still drains, so the file keeps one
entry per draining loop (t-GH-1297): a second loop that drains never wipes the
first one's issues, and a loop that ends clears only its own entry.

Each entry also names the lane letters its deliveries run on (issue #2495),
so the fresh loop counts them against the shared lane cap and never shows a
second delivery under a letter the draining loop still holds.

Each entry also notes when it was written (issue #2523): a listed issue whose
delivery ended on the trace after that moment holds no lane, so a draining
loop that never rewrites its entry costs the fresh loop nothing.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
from datetime import UTC, datetime
from typing import TYPE_CHECKING, NamedTuple

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence
    from pathlib import Path


class _Entry(NamedTuple):
    pid: int
    issues: list[str]
    lanes: list[str]
    since: str  # ISO time the entry was written; empty for an entry from before issue #2523


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _full_entries(path: Path) -> list[_Entry]:
    """Every entry the file holds; the one-loop form and an entry without lanes are read too."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return []
    raw = data.get("loops", [data]) if isinstance(data, dict) else []
    found: list[_Entry] = []
    for entry in raw if isinstance(raw, list) else []:
        try:
            issues = [str(issue) for issue in entry["issues"]]
            lanes = [str(lane) for lane in entry.get("lanes", [])]
            found.append(_Entry(int(entry["pid"]), issues, lanes, str(entry.get("since", ""))))
        except KeyError, TypeError, ValueError:
            continue
    return found


def _still_running(entry: _Entry, ended: Mapping[str, str]) -> _Entry:
    """The entry without the issues whose delivery ended after it was written (issue #2523).

    The lanes are named in the same order as the issues, so an ended issue's
    lane goes with it; an entry whose lanes do not pair up keeps them all.
    """
    if not entry.since:
        return entry
    gone = {issue for issue in entry.issues if ended.get(issue, "") > entry.since}
    if not gone:
        return entry
    issues = [issue for issue in entry.issues if issue not in gone]
    lanes = entry.lanes
    if len(lanes) == len(entry.issues):
        lanes = [lane for issue, lane in zip(entry.issues, lanes, strict=True) if issue not in gone]
    return entry._replace(issues=issues, lanes=lanes)


def _live_entries(root: Path | None, ended: Callable[[], Mapping[str, str]] | None) -> list[_Entry]:
    """The entries of live draining loops, less the deliveries the trace shows ended."""
    live = [entry for entry in _full_entries(forms.loop_draining_path(root)) if _alive(entry.pid)]
    if ended is None or not live:
        return live
    finished = ended()
    return [_still_running(entry, finished) for entry in live]


@contextlib.contextmanager
def _locked(path: Path) -> Iterator[None]:
    """Hold the hand-off's lock, so two loops never rewrite the file at once."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(f"{path.name}.lock").open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def announce(
    issues: Sequence[str],
    *,
    root: Path | None = None,
    pid: int | None = None,
    lanes: Sequence[str] = (),
) -> None:
    """Name the issues and lanes this loop still finishes; an empty list clears its own entry."""
    own = pid if pid is not None else os.getpid()
    path = forms.loop_draining_path(root)
    with _locked(path):
        kept = [entry for entry in _full_entries(path) if entry.pid != own and _alive(entry.pid)]
        if issues:
            kept.append(_Entry(own, list(issues), list(lanes), datetime.now(UTC).isoformat()))
        if not kept:
            path.unlink(missing_ok=True)
            return
        payload = {"loops": [entry._asdict() for entry in kept]}
        tmp = path.with_name(f"{path.name}.{own}.tmp")
        tmp.write_text(json.dumps(payload) + "\n", encoding="utf-8")
        tmp.replace(path)


def held(
    *, root: Path | None = None, ended: Callable[[], Mapping[str, str]] | None = None
) -> Mapping[str, str]:
    """The issues the live draining loops still finish, issue to holder; empty when none.

    ``ended`` maps an issue to when its delivery last ended on the trace; an
    issue that ended after its entry was written is no longer held.
    """
    found: dict[str, str] = {}
    for entry in _live_entries(root, ended):
        found.update(dict.fromkeys(entry.issues, f"draining loop {entry.pid}"))
    return found


def held_lanes(
    *, root: Path | None = None, ended: Callable[[], Mapping[str, str]] | None = None
) -> frozenset[str]:
    """The lane letters the live draining loops' deliveries still run on; empty when none."""
    return frozenset(lane for entry in _live_entries(root, ended) for lane in entry.lanes)


__all__ = ["announce", "held", "held_lanes"]
