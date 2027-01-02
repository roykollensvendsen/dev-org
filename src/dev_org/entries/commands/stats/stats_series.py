"""The Stats tab's series beyond merges, worked out from recorded events (issue #1450).

Each function takes the events the stats command already read, as plain
dictionaries, and the pull requests GitHub listed, and returns the series of
one chart of ``docs/design/tui-demo/stats_demo.py``: PRs by state, lanes in
use, how deliveries end, and time in each stage. Nothing here reads a file
or asks GitHub; the command does that and puts the result in its document.

It sits with the stats command, which works the series out, and the Stats tab
reads it from here; it moved out of the terminal view so the command no
longer leans on the view (issue #6435).
"""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.entries.commands.stats import stats_bottleneck, stats_checks, stats_models

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

#: The event types the four charts are drawn from.
WANTED = (
    "loop.picked",
    "session.started",
    "delivery.ended",
    "pr.opened",
    "pr.merged",
    "loop.failed",
    "delivery.waiting_on_ci",
    "merge.rebase_blocked",
    "loop.merge",
    "loop.skipped",
    stats_checks.CHECKS_EVENT,
    "main.red",
    "main.green",
    "failure.diagnosed",
    "delivery.ci_red",
    # The model a delivery ran on is named only here when its start says
    # "unknown", so PRs by model needs it (issue #6905).
    "session.usage",
)
STATES = ("open", "waiting on CI", "in conflict", "held for you")
OUTCOMES = ("PR opened", "draft or partial", "failed")
LANE_STEPS_PER_HOUR = 12
#: (window hours up to, block hours) for the Time in each stage chart.
BLOCKS = ((24, 2), (48, 4), (168, 12))
_HELD = re.compile(r"#(\d+) \(a PR the operator holds back")

Event = dict[str, object]


def _when(text: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text))
    except ValueError:
        return None


def _payload(event: Event) -> dict[str, object]:
    got = event.get("payload")
    return got if isinstance(got, dict) else {}


def _hour(when: datetime | None, start: datetime, hours: int) -> int | None:
    if when is None:
        return None
    i = int((when - start).total_seconds() // 3600)
    return i if 0 <= i < hours else None


def _distinct(
    events: Iterable[Event], start: datetime, hours: int, pick: Callable[[Event], list[str]]
) -> list[int]:
    sets: list[set[str]] = [set() for _ in range(hours)]
    for e in events:
        i = _hour(_when(e.get("occurred_at")), start, hours)
        if i is not None:
            sets[i].update(pick(e))
    return [len(s) for s in sets]


def _pr_of(kind: str) -> Callable[[Event], list[str]]:
    def pick(e: Event) -> list[str]:
        pr = _payload(e).get("pr")
        return [str(pr)] if e.get("event_type") == kind and pr is not None else []

    return pick


def _held(e: Event) -> list[str]:
    if e.get("event_type") != "loop.merge":
        return []
    return _HELD.findall(str(_payload(e).get("pass", "")))


def pr_states(
    events: list[Event], prs: list[dict[str, object]], start: datetime, hours: int
) -> dict[str, list[int]]:
    """Per hour: PRs open at its end, and PRs waiting on CI, in conflict or held for the owner in it."""
    spans = []
    for p in prs:
        opened = _when(p.get("createdAt"))
        if opened is not None:
            spans.append((opened, _when(p.get("mergedAt") or p.get("closedAt") or "")))
    open_ = []
    for i in range(hours):
        t = start + timedelta(hours=i + 1)
        open_.append(sum(1 for a, b in spans if a <= t and (b is None or b > t)))
    return {
        "open": open_,
        "waiting on CI": _distinct(events, start, hours, _pr_of("delivery.waiting_on_ci")),
        "in conflict": _distinct(events, start, hours, _pr_of("merge.rebase_blocked")),
        "held for you": _distinct(events, start, hours, _held),
    }


def busy_spans(events: list[Event], now: datetime) -> list[tuple[datetime, datetime]]:
    """From each pick to the end of its delivery; a delivery still running counts up to an hour."""
    started: dict[str, datetime] = {}
    spans = []
    for e in sorted(events, key=lambda e: str(e.get("occurred_at"))):
        t = _when(e.get("occurred_at"))
        task = str(e.get("task_id"))
        if t is None:
            continue
        if e.get("event_type") == "loop.picked":
            started[task] = t
        elif e.get("event_type") in ("delivery.ended", "loop.failed") and task in started:
            spans.append((started.pop(task), t))
    spans.extend((s, min(now, s + timedelta(hours=1))) for s in started.values())
    return spans


def lanes(
    events: list[Event], start: datetime, hours: int, now: datetime, configured: int
) -> dict[str, object]:
    """Lanes working every five minutes, never above the configured number of lanes."""
    spans = busy_spans(events, now)
    seen = {_payload(e).get("lane") for e in events if e.get("event_type") == "loop.picked"} - {None}
    capacity = configured or len(seen) or 1
    in_use = []
    for s in range(hours * LANE_STEPS_PER_HOUR + 1):
        t = start + timedelta(hours=s / LANE_STEPS_PER_HOUR)
        in_use.append(min(capacity, sum(1 for a, b in spans if a <= t < b)))
    return {"capacity": capacity, "per_hour_steps": LANE_STEPS_PER_HOUR, "in_use": in_use}


def outcomes(events: list[Event], start: datetime, hours: int) -> dict[str, list[int]]:
    """Per hour: deliveries that opened a PR, opened a draft or partial one, or failed."""
    out = {name: [0] * hours for name in OUTCOMES}
    for e in events:
        kind = e.get("event_type")
        i = _hour(_when(e.get("occurred_at")), start, hours)
        if i is None or kind not in ("delivery.ended", "loop.failed"):
            continue
        p = _payload(e)
        if kind == "delivery.ended" and p.get("pr_opened"):
            out["draft or partial" if p.get("draft") or p.get("partial") else "PR opened"][i] += 1
        else:
            out["failed"][i] += 1
    return out


@dataclass(frozen=True)
class Passage:
    """One pull request's way from the pick to the merge."""

    picked: datetime
    opened: datetime
    merged: datetime
    task: str = ""
    pr: str = ""


def _openings(ordered: list[Event]) -> dict[str, tuple[str, datetime, datetime]]:
    """Per PR its task, that task's first pick and the PR's first opening after it."""
    picked: dict[str, datetime] = {}
    opened: dict[str, tuple[str, datetime, datetime]] = {}
    for e in ordered:
        t = _when(e.get("occurred_at"))
        task = str(e.get("task_id"))
        if t is None:
            continue
        if e.get("event_type") == "loop.picked":
            picked.setdefault(task, t)
        elif e.get("event_type") == "pr.opened" and task in picked:
            opened.setdefault(str(_payload(e).get("pr")), (task, picked[task], t))
    return opened


def _github_merges(prs: list[dict[str, object]]) -> dict[str, datetime]:
    """When each PR merged, for those GitHub listed with a merge time."""
    timed = [(str(p.get("number")), _when(p.get("mergedAt") or "")) for p in prs]
    return {pr: when for pr, when in timed if when is not None}


def _first_merges(ordered: list[Event], prs: list[dict[str, object]]) -> dict[str, datetime]:
    """When each PR merged: GitHub's time when it listed one, else the first merge event's."""
    merged: dict[str, datetime] = {}
    for t, e in _timed(ordered, "pr.merged"):
        merged.setdefault(str(_payload(e).get("pr")), t)
    return merged | _github_merges(prs)


def passages(events: list[Event], prs: list[dict[str, object]]) -> list[Passage]:
    """Every merged PR whose pick and opening are in the events."""
    ordered = sorted(events, key=lambda e: str(e.get("occurred_at")))
    merged = _first_merges(ordered, prs)
    return [
        Passage(picked, opened, merged[pr], task, pr)
        for pr, (task, picked, opened) in _openings(ordered).items()
        if pr in merged and merged[pr] >= opened
    ]


def stage_block(hours: int) -> int:
    """Hours per time block: 2 in a day's window, 4 in two days', 12 in a week's."""
    return next((size for most, size in BLOCKS if hours <= most), BLOCKS[-1][1])


def splits(
    events: list[Event], prs: list[dict[str, object]], runs: list[stats_checks.Run]
) -> list[tuple[Passage, stats_checks.Split]]:
    """Every merged PR's passage, split into the engine writing, local checks, CI and the wait after."""
    branch = {str(p.get("number")): str(p.get("headRefName", "")) for p in prs}
    out = []
    checked = stats_checks.local_index(events)
    for p in passages(events, prs):
        local = stats_checks.local_minutes(checked, p.task, p.picked, p.opened)
        mine = [r for r in runs if branch.get(p.pr) and r.branch == branch.get(p.pr)]
        out.append((p, stats_checks.split(p.picked, p.opened, p.merged, local, mine)))
    return out


def stages(
    events: list[Event],
    prs: list[dict[str, object]],
    start: datetime,
    hours: int,
    runs: list[stats_checks.Run] | None = None,
) -> dict[str, object]:
    """Per time block the median minutes of each part of a delivery, and how many merged."""
    block = stage_block(hours)
    done = splits(events, prs, runs or [])
    parts: dict[str, list[float]] = {"engine_min": [], "local_min": [], "ci_min": [], "wait_min": []}
    merged: list[int] = []
    for b in range(0, hours, block):
        lo, hi = start + timedelta(hours=b), start + timedelta(hours=b + block)
        inside = [s for p, s in done if lo <= p.merged < hi]
        parts["engine_min"].append(_median([s.engine for s in inside]))
        parts["local_min"].append(_median([s.local for s in inside]))
        parts["ci_min"].append(_median([s.ci for s in inside]))
        parts["wait_min"].append(_median([s.wait for s in inside]))
        merged.append(len(inside))
    return {"block": block, **parts, "merged": merged}


def _blocks(start: datetime, hours: int) -> list[tuple[datetime, datetime]]:
    block = stage_block(hours)
    return [(start + timedelta(hours=b), start + timedelta(hours=b + block)) for b in range(0, hours, block)]


def _timed(events: list[Event], kind: str) -> list[tuple[datetime, Event]]:
    out = []
    for e in events:
        if e.get("event_type") != kind:
            continue
        t = _when(e.get("occurred_at"))
        if t is not None:
            out.append((t, e))
    return out


def merge_times(events: list[Event], prs: list[dict[str, object]]) -> list[datetime]:
    """When each PR merged, once per PR: GitHub's time when it listed the PR, else the trace's."""
    merged = {str(_payload(e).get("pr")): t for t, e in _timed(events, "pr.merged")}
    return list((merged | _github_merges(prs)).values())


def yield_(
    events: list[Event], prs: list[dict[str, object]], start: datetime, hours: int
) -> dict[str, object]:
    """Per time block: deliveries started, PRs merged, and issues started more than once."""
    picks = _timed(events, "loop.picked")
    merges = merge_times(events, prs)
    started, merged, again = [], [], []
    for lo, hi in _blocks(start, hours):
        tasks = [str(e.get("task_id")) for t, e in picks if lo <= t < hi]
        started.append(len(tasks))
        merged.append(sum(1 for m in merges if lo <= m < hi))
        again.append(sum(1 for task in set(tasks) if tasks.count(task) > 1))
    return {"block": stage_block(hours), "started": started, "merged": merged, "again": again}


def red_spans(events: list[Event], now: datetime) -> list[tuple[datetime, datetime]]:
    """Each stretch main stood red: from the first main.red to the next main.green, or now."""
    turns = sorted(_timed(events, "main.red") + _timed(events, "main.green"), key=lambda te: te[0])
    spans, since = [], None
    for t, e in turns:
        red = e.get("event_type") == "main.red"
        if red and since is None:
            since = t
        elif not red and since is not None:
            spans.append((since, t))
            since = None
    if since is not None:
        spans.append((since, now))
    return spans


def red_minutes(events: list[Event], start: datetime, hours: int, now: datetime) -> list[float]:
    """Minutes main stood red in each hour of the window."""
    spans = red_spans(events, now)
    out = []
    for i in range(hours):
        lo, hi = start + timedelta(hours=i), start + timedelta(hours=i + 1)
        overlap = [(min(b, hi) - max(a, lo)).total_seconds() / 60 for a, b in spans]
        out.append(round(sum(m for m in overlap if m > 0), 1))
    return out


def red_turns(events: list[Event], start: datetime, hours: int, now: datetime) -> int:
    """How many times main turned red inside the window (issue #2176)."""
    end = start + timedelta(hours=hours)
    return sum(1 for a, _ in red_spans(events, now) if start <= a < end)


def _failed(e: Event) -> bool:
    kind = e.get("event_type")
    if kind == "delivery.ended":
        return not _payload(e).get("pr_opened")
    return kind in ("delivery.ci_red", "loop.failed")


def diagnoses(events: list[Event], start: datetime, hours: int) -> dict[str, object]:
    """Per time block: failures, and diagnoses ended with a fix PR, an issue, or no cause found."""
    got = [(t, str(_payload(e).get("result", ""))) for t, e in _timed(events, "failure.diagnosed")]
    timed = [(t, e) for e in events if (t := _when(e.get("occurred_at"))) is not None]
    out: dict[str, list[int]] = {"pr": [], "issue": [], "none": [], "failures": []}
    for lo, hi in _blocks(start, hours):
        inside = [r for t, r in got if lo <= t < hi]
        out["pr"].append(inside.count("pr"))
        out["issue"].append(inside.count("issue"))
        out["none"].append(len(inside) - inside.count("pr") - inside.count("issue"))
        out["failures"].append(sum(1 for t, e in timed if lo <= t < hi and _failed(e)))
    return {"block": stage_block(hours), **out}


def _median(values: list[float]) -> float:
    return round(statistics.median(values), 1) if values else 0.0


@dataclass(frozen=True)
class Recorded:
    """What the stats command read besides merges: the trace's events and the configured lanes."""

    events: list[Event]
    configured_lanes: int = 0
    runs: tuple[dict[str, object], ...] = ()


def series(
    recorded: Recorded, prs: list[dict[str, object]], *, start: datetime, hours: int, now: datetime
) -> dict[str, object]:
    """The four charts' series of one window, as the stats document carries them."""
    events = recorded.events
    runs = stats_checks.ci_runs(recorded.runs)
    block = stage_block(hours)
    return {
        "states": pr_states(events, prs, start, hours),
        "lanes": lanes(events, start, hours, now, recorded.configured_lanes),
        "outcomes": outcomes(events, start, hours),
        "stages": stages(events, prs, start, hours, runs),
        "checks": stats_checks.checks(events, runs, start, hours, block),
        "skips": stats_bottleneck.skips(events, start, hours),
        "yield": yield_(events, prs, start, hours),
        "red": {
            "minutes": red_minutes(events, start, hours, now),
            "turns": red_turns(events, start, hours, now),
        },
        "diagnosed": diagnoses(events, start, hours),
        "summary": summary(events, prs, start),
        "before": before(events, prs, start, hours),
        "models": stats_models.models(events, prs, runs, start=start, hours=hours),
    }


def before(
    events: list[Event], prs: list[dict[str, object]], start: datetime, hours: int
) -> dict[str, float]:
    """The effect figures' totals over the same span just before the window (issue #2146)."""
    lo = start - timedelta(hours=hours)
    got = yield_(events, prs, lo, hours)
    found = diagnoses(events, lo, hours)
    return {
        "started": sum(_ints(got, "started")),
        "merged": sum(_ints(got, "merged")),
        "again": sum(_ints(got, "again")),
        "red": round(sum(red_minutes(events, lo, hours, start)), 1),
        "diagnosed": sum(_ints(found, "pr")) + sum(_ints(found, "issue")),
    }


def _ints(part: dict[str, object], key: str) -> list[int]:
    got = part.get(key)
    return [int(n) for n in got] if isinstance(got, list) else []


def summary(events: list[Event], prs: list[dict[str, object]], start: datetime) -> dict[str, object]:
    """The bottleneck panel's medians in hours and the merge passes of the window."""
    done = [p for p in passages(events, prs) if p.merged >= start]
    out = stats_bottleneck.merge_passes(events, start)
    if done:
        out["engine_h"] = statistics.median((p.opened - p.picked).total_seconds() / 3600 for p in done)
        out["wait_h"] = statistics.median((p.merged - p.opened).total_seconds() / 3600 for p in done)
    return out
