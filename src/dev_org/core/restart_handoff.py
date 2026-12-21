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
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
from typing import TYPE_CHECKING

from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _entries(path: Path) -> list[tuple[int, list[str]]]:
    """Every (pid, issues) entry the file holds; the one-loop form is read too."""
    return [(pid, issues) for pid, issues, _lanes in _full_entries(path)]


def _full_entries(path: Path) -> list[tuple[int, list[str], list[str]]]:
    """Every (pid, issues, lanes) entry; an entry written before lanes has none."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return []
    raw = data.get("loops", [data]) if isinstance(data, dict) else []
    found: list[tuple[int, list[str], list[str]]] = []
    for entry in raw if isinstance(raw, list) else []:
        try:
            issues = [str(issue) for issue in entry["issues"]]
            found.append((int(entry["pid"]), issues, [str(lane) for lane in entry.get("lanes", [])]))
        except KeyError, TypeError, ValueError:
            continue
    return found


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
        kept = [entry for entry in _full_entries(path) if entry[0] != own and _alive(entry[0])]
        if issues:
            kept.append((own, list(issues), list(lanes)))
        if not kept:
            path.unlink(missing_ok=True)
            return
        payload = {"loops": [{"pid": p, "issues": held, "lanes": used} for p, held, used in kept]}
        tmp = path.with_name(f"{path.name}.{own}.tmp")
        tmp.write_text(json.dumps(payload) + "\n", encoding="utf-8")
        tmp.replace(path)


def held(*, root: Path | None = None) -> Mapping[str, str]:
    """The issues the live draining loops still finish, issue to holder; empty when none."""
    found: dict[str, str] = {}
    for pid, issues in _entries(forms.loop_draining_path(root)):
        if _alive(pid):
            found.update(dict.fromkeys(issues, f"draining loop {pid}"))
    return found


def held_lanes(*, root: Path | None = None) -> frozenset[str]:
    """The lane letters the live draining loops' deliveries still run on; empty when none."""
    path = forms.loop_draining_path(root)
    return frozenset(lane for pid, _issues, lanes in _full_entries(path) if _alive(pid) for lane in lanes)


__all__ = ["announce", "held", "held_lanes"]
