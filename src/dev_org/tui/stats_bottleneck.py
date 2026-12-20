"""Why issues are not picked, and the panel that names the bottleneck (issue #1451).

Built to the rules of ``docs/design/tui-demo/stats_demo.py``: the loop's
``loop.skipped`` reasons are sorted into a few kinds and counted as distinct
issues per hour, and a panel under every chart gives the window's numbers and
names the biggest bottleneck with the tab to look in. One change from the
demo, as its PR #1448 asked: an issue that only waits for another issue is
no stall the owner or the loop can act on, so it ranks below those that are.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Any

#: Kinds of reasons for passing over an issue, each with the words that mark it.
SKIP_KINDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("lanes full", ("deliveries at once",)),
    ("files held by an open PR", ("held by #", "overlap a delivery")),
    ("waits for another issue", ("waits for #",)),
    ("waits for the owner", ("needs:human", "operator", "owner")),
    ("too big", ("split",)),
    (
        "issue not ready",
        (
            "no list of files",
            "missing",
            "no ## ",
            "criteria",
            "does not say why",
            "depends on list",
            "type label",
        ),
    ),
)
OTHER = "other"
DEPENDENCY = "waits for another issue"
#: Reasons that are no bottleneck: not on the board yet, or already being worked.
SKIP_IGNORED = (
    "epic",
    "already deli",
    "not a delivery",
    "closed",
    "not labelled ready",
    "already has an open pr",
    "is running in this loop",
    "draft waits on ci",
    "live session holds",
)
#: A free-lane finding whose only cause is dependencies weighs this much of its share.
DEPENDENCY_WEIGHT = 0.5
FREE_LANES = 0.6
MANY_FAILED = 0.3
STALLED = 0.8
_REASON = re.compile(r"#\d+ \(([^)]+)\)")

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


def skip_kind(reason: str) -> str | None:
    """The kind of a ``loop.skipped`` reason, or None when it is no bottleneck."""
    low = reason.lower()
    if any(word in low for word in SKIP_IGNORED):
        return None
    return next((name for name, words in SKIP_KINDS if any(w in low for w in words)), OTHER)


def skips(events: list[Event], start: datetime, hours: int) -> dict[str, list[int]]:
    """Per kind, the distinct issues the loop passed over in each hour."""
    sets: dict[str, list[set[str]]] = {}
    for e in events:
        if e.get("event_type") != "loop.skipped":
            continue
        p = _payload(e)
        i = _hour(_when(e.get("occurred_at")), start, hours)
        kind = skip_kind(str(p.get("reason", "")))
        if i is None or kind is None:
            continue
        sets.setdefault(kind, [set() for _ in range(hours)])[i].add(str(p.get("external_id")))
    return {k: [len(s) for s in v] for k, v in sets.items()}


def merge_passes(events: list[Event], start: datetime) -> dict[str, object]:
    """The window's merge passes: how many, how many merged nothing, and why a PR was most often passed."""
    passes = [
        str(_payload(e).get("pass", ""))
        for e in events
        if e.get("event_type") == "loop.merge" and (_when(e.get("occurred_at")) or start) >= start
    ]
    reasons: Counter[str] = Counter()
    for text in passes:
        for why in _REASON.findall(text):
            reasons[why.split(";")[0][:60]] += 1
    top = reasons.most_common(1)
    return {
        "passes": len(passes),
        "stalled": sum(1 for t in passes if t.startswith("no mergeable PR")),
        "top_reason": top[0][0] if top else "",
    }


def fmt_h(h: float) -> str:
    """Hours as minutes under an hour, else hours with one decimal."""
    return f"{h * 60:.0f} min" if h < 1 else f"{h:.1f} h"


def _part(doc: dict[str, object], key: str) -> dict[str, Any]:
    got = doc.get(key)
    return got if isinstance(got, dict) else {}


def _free_lanes(use: float, top: dict[str, int]) -> tuple[float, str]:
    """The free-lane finding, its cause the commonest kind the owner or the loop can act on."""
    acting = {k: n for k, n in top.items() if k != DEPENDENCY and n}
    if acting:
        cause = max(acting, key=lambda k: acting[k])
        weight = 1.0
    elif top.get(DEPENDENCY):
        cause, weight = DEPENDENCY, DEPENDENCY_WEIGHT
    else:
        return (
            1 - use,
            (
                f"[red]Lanes stand free {1 - use:.0%} of the time[/red] and nothing waits: "
                "the board is empty. Look in Board."
            ),
        )
    return (
        (1 - use) * weight,
        (
            f"[red]Lanes stand free {1 - use:.0%} of the time.[/red] Most issues are not picked "
            f"because: [b]{cause}[/b]. Look in Flow (Not picked)."
        ),
    )


@dataclass(frozen=True)
class Numbers:
    """The window's own numbers, which the box shows and the findings weigh."""

    hours: int
    merged: int
    use: float
    capacity: int
    busy: bool
    failed: float
    engine_h: float | None
    wait_h: float | None
    summary: dict[str, Any]
    skips: dict[str, int]


def numbers(doc: dict[str, object]) -> Numbers:
    """Read the window's numbers out of a stats document."""
    hours = int(str(doc.get("hours", 24))) or 24
    lanes = _part(doc, "lanes")
    in_use = [int(n) for n in lanes.get("in_use", [])]
    capacity = int(lanes.get("capacity", 1)) or 1
    ends = _part(doc, "outcomes")
    total = sum(sum(v) for v in ends.values())
    summary = _part(doc, "summary")
    return Numbers(
        hours=hours,
        merged=sum(int(n) for n in _part(doc, "merges").get("per_hour", [])),
        use=sum(in_use) / max(len(in_use) * capacity, 1),
        capacity=capacity,
        busy=bool(in_use),
        failed=sum(ends.get("failed", [])) / total if total else 0.0,
        engine_h=summary.get("engine_h"),
        wait_h=summary.get("wait_h"),
        summary=summary,
        skips={k: sum(v) for k, v in _part(doc, "skips").items()},
    )


def _stage(eng: float, wait: float | None, why: str) -> tuple[float, str]:
    """The finding about the slower of the engine and the wait to merge."""
    if wait is not None and wait > eng:
        return (
            wait / (wait + eng),
            (
                f"[yellow]PRs wait longer to merge ({fmt_h(wait)}) than the engine works "
                f"({fmt_h(eng)}).[/yellow] The merge pass most often passes over a PR because: "
                f"[b]{why}[/b]. Look in Needs you and Flow."
            ),
        )
    return (
        eng / ((wait or 0) + eng) if eng else 0.0,
        (
            f"[yellow]The engine is the slow stage ({fmt_h(eng)} per delivery).[/yellow] "
            "Look in History for the slowest deliveries."
        ),
    )


def _stalled(n: Numbers) -> bool:
    passes = int(n.summary.get("passes", 0))
    return bool(passes) and int(n.summary.get("stalled", 0)) / passes > STALLED and n.merged == 0


def findings(doc: dict[str, object]) -> list[str]:
    """The bottleneck first, then up to two more findings, each naming the tab to look in."""
    n = numbers(doc)
    found: list[tuple[float, str]] = []
    if n.busy and n.use < FREE_LANES:
        found.append(_free_lanes(n.use, n.skips))
    if n.engine_h is not None:
        found.append(_stage(n.engine_h, n.wait_h, n.summary.get("top_reason") or "no reason recorded"))
    if n.failed > MANY_FAILED:
        text = f"[red]{n.failed:.0%} of deliveries fail.[/red] Look in History for the failed ones and why."
        found.append((n.failed, text))
    if _stalled(n):
        found.append((1.0, "[red]Nothing merged in this window.[/red] Look in Flow (merge pass)."))
    found.sort(key=lambda f: -f[0])
    return [text for _, text in found[:3]]
