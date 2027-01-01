"""What the deliveries that touched each module went through, read from the trace (issue #1731).

The Hotspots view and the cleanup groomer show, beside each module's
findings, how many issues touched it in the last days, how many attempts they
took, how many merged, how many ended without a ready pull request, and how
many conflicts were handed back on its files.
"""

from __future__ import annotations

import json
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core.observe.quality.quality.measure import module_of
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

#: The events that carry a delivery's files, its end, a merge, or a conflict.
FILE_EVENTS = ("task.progress", "delivery.kept_aborted_work", "rebase.handed_back")
#: The counts every module starts from.
COUNTS = ("issues", "attempts", "merged", "failed", "conflicts")


class _Tally:
    def __init__(self, module_of: Callable[[str], str | None]) -> None:
        self.module_of = module_of
        self.files: dict[str, set[str]] = defaultdict(set)
        self.attempts: dict[str, int] = defaultdict(int)
        self.failed: dict[str, int] = defaultdict(int)
        self.pr_task: dict[str, str] = {}
        self.merged: set[str] = set()
        self.conflicts: dict[str, int] = defaultdict(int)

    def take(self, kind: str, task: str, p: dict[str, Any]) -> None:
        if kind in FILE_EVENTS:
            self.files[task].update(f for f in p.get("files") or [] if isinstance(f, str))
        elif kind == "pr.merged":
            self.merged.add(str(p.get("pr")))
        elif kind == "merge.conflict_returned":
            self._conflict(p)
        elif kind == "delivery.ended":
            self._ended(task, p)

    def _conflict(self, p: dict[str, Any]) -> None:
        mods = {self.module_of(h) for h in p.get("hunks") or [] if isinstance(h, str)}
        for mod in mods - {None}:
            self.conflicts[str(mod)] += 1

    def _ended(self, task: str, p: dict[str, Any]) -> None:
        self.attempts[task] += 1
        if p.get("pr"):
            self.pr_task[str(p["pr"])] = task
        if not p.get("pr_opened") or p.get("partial"):
            self.failed[task] += 1

    def counts(self) -> dict[str, dict[str, int]]:
        merged = {self.pr_task[pr] for pr in self.merged if pr in self.pr_task}
        out: dict[str, dict[str, int]] = defaultdict(lambda: dict.fromkeys(COUNTS, 0))
        for task, files in self.files.items():
            for mod in {self.module_of(f) for f in files} - {None}:
                row = out[str(mod)]
                row["issues"] += 1
                row["attempts"] += self.attempts.get(task, 0)
                row["merged"] += task in merged
                row["failed"] += self.failed.get(task, 0)
        for mod, n in self.conflicts.items():
            out[mod]["conflicts"] = n
        return dict(out)


def event_time(event: dict[str, Any]) -> float | None:
    """When an event happened, in seconds; None for an event without a readable time."""
    try:
        return datetime.fromisoformat(str(event["occurred_at"])).timestamp()
    except KeyError, ValueError:
        return None


def delivery_counts(
    events: Iterable[dict[str, Any]],
    module_of: Callable[[str], str | None],
    since: float,
) -> dict[str, dict[str, int]]:
    """Per module: issues, attempts, merged, failed and conflicts in the events from ``since`` on.

    ``module_of`` names the module of a repository path, or None for a path
    that is no module's source (a test, a document).
    """
    tally = _Tally(module_of)
    for event in events:
        when = event_time(event)
        if when is None or when < since:
            continue
        tally.take(
            str(event.get("event_type", "")), str(event.get("task_id", "")), event.get("payload") or {}
        )
    return tally.counts()


def read_trace(trace: Path) -> Iterable[dict[str, Any]]:
    """The trace's events, one JSON object a line; a broken line is skipped."""
    if not trace.exists():
        return
    with trace.open(errors="ignore") as lines:
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                yield event


def source_module(path: str) -> str | None:
    """The module of a repository path under ``src/dev_org``; None for a test or any other file."""
    if not path.startswith("src/dev_org/") or not path.endswith(".py") or "/tests/" in path:
        return None
    return module_of(Path(path).relative_to("src/dev_org"))


def recent(days: int = 30, trace: Path | None = None) -> dict[str, dict[str, int]]:
    """Per module, what the deliveries of the last ``days`` went through, from dev-org's own trace."""
    since = time.time() - days * 86400
    return delivery_counts(read_trace(trace or forms.config_dir() / "follow.jsonl"), source_module, since)
