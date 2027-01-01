"""What decoupling does for each delivery, for the whole system, read from the trace (issue #3742).

The structural grades can move the wrong way while the code gets easier to
change. What decoupling is for is that one issue is delivered without
touching half the system, in few attempts and without red CI. This file adds
those three facts up for the last 7 days and the 7 days before: the median
number of modules a merged delivery touched, the share of pull requests whose
first CI verdict was red, and the median attempts per merged issue. Each value
carries how many deliveries it is read from; a week without any reads as
``None``, never as 0. The modules of a merged delivery are read from the
``changed_files`` of its ``delivery.ended`` record, the whole branch's changes,
so a record whose progress happened to name only tests is not mistaken for a
delivery that changed no module (issue #4074).
"""

from __future__ import annotations

import statistics
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from dev_org.core.observe.quality.quality.deliveries import event_time, read_trace, source_module
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path

#: One week in seconds.
WEEK = 7 * 86400
#: The events that give a pull request's CI verdict, and whether it was red.
CI_VERDICTS = {"delivery.ci_red": True, "delivery.ready_on_ci": False}


@dataclass
class _Facts:
    files: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    attempts: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    pr_task: dict[str, str] = field(default_factory=dict)
    merged_at: dict[str, float] = field(default_factory=dict)
    first_ci: dict[str, tuple[float, bool]] = field(default_factory=dict)

    def take(self, kind: str, task: str, p: dict[str, Any], when: float) -> None:
        pr = str(p.get("pr") or "")
        if kind == "delivery.ended":
            self._ended(task, pr, p)
        elif pr:
            self._pr_event(kind, pr, when)

    def _pr_event(self, kind: str, pr: str, when: float) -> None:
        if kind == "pr.merged":
            self.merged_at.setdefault(pr, when)
        elif kind in CI_VERDICTS:
            self.first_ci.setdefault(pr, (when, CI_VERDICTS[kind]))

    def _ended(self, task: str, pr: str, p: dict[str, Any]) -> None:
        self.attempts[task] += 1
        changed = p.get("changed_files") or []
        if isinstance(changed, list):
            self.files[task].update(f for f in changed if isinstance(f, str))
        if pr:
            self.pr_task[pr] = task


def _median(values: list[int]) -> dict[str, Any]:
    return {"value": statistics.median(values) if values else None, "deliveries": len(values)}


def _share(reds: list[bool]) -> dict[str, Any]:
    return {"value": round(sum(reds) / len(reds), 3) if reds else None, "deliveries": len(reds)}


def _merged_tasks(facts: _Facts, start: float, end: float) -> list[str]:
    in_week = [pr for pr, at in facts.merged_at.items() if start <= at < end]
    return sorted({facts.pr_task[pr] for pr in in_week if pr in facts.pr_task})


def _week(facts: _Facts, module_of: Callable[[str], str | None], start: float, end: float) -> dict[str, Any]:
    tasks = _merged_tasks(facts, start, end)
    touched = [len({module_of(f) for f in facts.files[t]} - {None}) for t in tasks if facts.files[t]]
    reds = [red for at, red in facts.first_ci.values() if start <= at < end]
    return {
        "modules_per_merged_delivery": _median(touched),
        "first_ci_red_share": _share(reds),
        "attempts_per_merged_issue": _median([facts.attempts[t] for t in tasks if facts.attempts.get(t)]),
    }


def delivery_effect(
    events: Iterable[dict[str, Any]],
    module_of: Callable[[str], str | None],
    now: float,
) -> dict[str, Any]:
    """The three numbers for the last 7 days before ``now`` and the 7 days before those."""
    facts = _Facts()
    for event in events:
        when = event_time(event)
        if when is None:
            continue
        kind = str(event.get("event_type", ""))
        facts.take(kind, str(event.get("task_id", "")), event.get("payload") or {}, when)
    return {
        "last_7_days": _week(facts, module_of, now - WEEK, now),
        "7_days_before": _week(facts, module_of, now - 2 * WEEK, now - WEEK),
    }


def recent(trace: Path | None = None, now: float | None = None) -> dict[str, Any]:
    """The system's delivery effect from dev-org's own trace, as ``dev-org quality --json`` prints it."""
    events = read_trace(trace or forms.config_dir() / "follow.jsonl")
    return delivery_effect(events, source_module, time.time() if now is None else now)
