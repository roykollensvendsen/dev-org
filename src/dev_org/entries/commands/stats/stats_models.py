"""Per model, the pull requests dev-org opened and merged (issue #4469).

The stats document already counts merges and the other series; this adds who
made each pull request. A pull request's engine and model are read from what
the trace recorded, never guessed: the engine is the event's source and the
model comes from the delivery's ``session.started``. A pull request whose
model was not recorded counts under ``unknown``. For each model it also works
out how many pull requests passed CI on the first run, out of those with a CI
verdict, and the median number of picks per merged pull request. Nothing here
reads a file or asks GitHub; the command does that and puts the result in its
document. The chart that draws these numbers is out of scope.
"""

from __future__ import annotations

import statistics
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.entries.commands.stats import stats_checks

Event = dict[str, object]
UNKNOWN = "unknown"


def _payload(event: Event) -> dict[str, object]:
    got = event.get("payload")
    return got if isinstance(got, dict) else {}


def _when(text: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text))
    except ValueError:
        return None


def _hour(when: datetime, start: datetime, hours: int) -> int | None:
    i = int((when - start).total_seconds() // 3600)
    return i if 0 <= i < hours else None


def _key(engine: str, model: str) -> str:
    return f"{engine}/{model}"


def _named(payload: dict[str, object]) -> str | None:
    """The model a record names, or None for none or the word ``unknown``."""
    model = payload.get("model")
    return model if isinstance(model, str) and model and model != UNKNOWN else None


def _usage_models(events: Iterable[Event]) -> dict[tuple[str, object], str]:
    """The model each attempt's first ``session.usage`` that names one recorded."""
    out: dict[tuple[str, object], str] = {}
    for e in events:
        model = _named(_payload(e)) if e.get("event_type") == "session.usage" else None
        if model is not None:
            out.setdefault((str(e.get("task_id")), e.get("attempt_id")), model)
    return out


def _sessions_of(events: list[Event]) -> dict[tuple[str, object], tuple[str, str]]:
    """The engine and model of each delivery, read from its session start and usage.

    The engine is the source of the attempt's ``session.started``. The model is
    the one the start names, else the one its first usage record names.
    """
    used = _usage_models(events)
    out: dict[tuple[str, object], tuple[str, str]] = {}
    for e in events:
        if e.get("event_type") != "session.started":
            continue
        key = (str(e.get("task_id")), e.get("attempt_id"))
        model = _named(_payload(e)) or used.get(key, UNKNOWN)
        out[key] = (str(e.get("source") or UNKNOWN), model)
    return out


def _openings(
    events: Iterable[Event], sessions: dict[tuple[str, object], tuple[str, str]]
) -> dict[str, tuple[str, str, datetime, str]]:
    """Each PR's engine, model, opening time and task, from its attempt and its opening."""
    out: dict[str, tuple[str, str, datetime, str]] = {}
    for e in events:
        if e.get("event_type") != "pr.opened":
            continue
        pr = _payload(e).get("pr")
        when = _when(e.get("occurred_at"))
        if pr is None or when is None:
            continue
        task = str(e.get("task_id"))
        engine, model = sessions.get((task, e.get("attempt_id")), (UNKNOWN, UNKNOWN))
        out[str(pr)] = (engine, model, when, task)
    return out


def _merged(events: Iterable[Event], prs: list[dict[str, object]]) -> dict[str, datetime]:
    """When each PR merged: GitHub's time when any PR has one, else the trace's."""
    github: dict[str, datetime] = {}
    for p in prs:
        when = _when(p.get("mergedAt"))
        if when is not None:
            github[str(p.get("number"))] = when
    if github:
        return github
    out: dict[str, datetime] = {}
    for e in events:
        if e.get("event_type") != "pr.merged":
            continue
        pr = _payload(e).get("pr")
        when = _when(e.get("occurred_at"))
        if pr is not None and when is not None:
            out.setdefault(str(pr), when)
    return out


def _pairs(
    openings: dict[str, tuple[str, str, datetime, str]], merged: dict[str, datetime]
) -> set[tuple[str, str]]:
    """Every engine/model pair a PR was opened or merged under."""
    pairs = {(engine, model) for engine, model, _when, _task in openings.values()}
    for pr in merged:
        engine, model = openings.get(pr, (UNKNOWN, UNKNOWN))[:2]
        pairs.add((engine, model))
    return pairs


def _series(
    openings: dict[str, tuple[str, str, datetime, str]],
    merged: dict[str, datetime],
    pairs: set[tuple[str, str]],
    start: datetime,
    hours: int,
) -> dict[str, dict[str, list[int]]]:
    """Per engine/model the PRs opened and merged in each hour of the window."""
    out = {_key(engine, model): {"opened": [0] * hours, "merged": [0] * hours} for engine, model in pairs}
    for engine, model, when, _task in openings.values():
        i = _hour(when, start, hours)
        if i is not None:
            out[_key(engine, model)]["opened"][i] += 1
    for pr, when in merged.items():
        i = _hour(when, start, hours)
        if i is None:
            continue
        engine, model = openings.get(pr, (UNKNOWN, UNKNOWN))[:2]
        out[_key(engine, model)]["merged"][i] += 1
    return out


def _passed_first(verdict: list[stats_checks.Run]) -> int:
    """1 when a PR's first CI run with a verdict passed, else 0; 0 when there is none."""
    if not verdict:
        return 0
    return 0 if min(verdict, key=lambda r: r.started).failed else 1


def _first_run_passes(
    prs: list[dict[str, object]],
    runs: list[stats_checks.Run],
    openings: dict[str, tuple[str, str, datetime, str]],
) -> dict[str, tuple[int, int]]:
    """Per model how many PRs passed their first CI run, out of those with a verdict."""
    branch = {str(p.get("number")): str(p.get("headRefName", "")) for p in prs}
    out: dict[str, tuple[int, int]] = {}
    for pr, (_engine, model, _when, _task) in openings.items():
        mine = [r for r in runs if r.branch == branch.get(pr)]
        verdict = [r for r in mine if not r.cancelled]
        passed, seen = out.get(model, (0, 0))
        out[model] = (passed + _passed_first(verdict), seen + (1 if verdict else 0))
    return out


def _attempt_counts(
    events: Iterable[Event],
    merged: dict[str, datetime],
    openings: dict[str, tuple[str, str, datetime, str]],
) -> dict[str, list[int]]:
    """Per model the pick counts of its merged PRs, one count per merged PR."""
    picked: dict[str, int] = {}
    for e in events:
        if e.get("event_type") == "loop.picked":
            task = str(e.get("task_id"))
            picked[task] = picked.get(task, 0) + 1
    counts: dict[str, list[int]] = {}
    for pr in merged:
        info = openings.get(pr)
        if info is None:
            continue
        counts.setdefault(info[1], []).append(picked.get(info[3], 0))
    return counts


def _stats(
    pairs: set[tuple[str, str]],
    first: dict[str, tuple[int, int]],
    attempts: dict[str, list[int]],
) -> dict[str, object]:
    """Per model the first-run CI passes, the verdicts, and the median picks per merged PR."""
    out: dict[str, object] = {}
    for _engine, model in pairs:
        passed, seen = first.get(model, (0, 0))
        counts = attempts.get(model, [])
        out[model] = {
            "passed_first_run": passed,
            "with_verdict": seen,
            "attempts_median": statistics.median(counts) if counts else None,
        }
    return out


def models(
    events: list[Event],
    prs: list[dict[str, object]],
    runs: list[stats_checks.Run],
    *,
    start: datetime,
    hours: int,
) -> dict[str, object]:
    """The window's per-model pull requests, as the stats document carries them."""
    openings = _openings(events, _sessions_of(events))
    merged = _merged(events, prs)
    pairs = _pairs(openings, merged)
    first = _first_run_passes(prs, runs, openings)
    attempts = _attempt_counts(events, merged, openings)
    return {
        "per_hour": _series(openings, merged, pairs, start, hours),
        "stats": _stats(pairs, first, attempts),
    }
