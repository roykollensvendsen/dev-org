"""How big an issue is, foreseen from past deliveries (issue #4441).

The shape check counts criteria and expected files, but an issue's real size
was found out only by delivering it. This module reads past deliveries (the
trace's ``delivery.ended`` records, joined with the files each pull request
touched) and measures, for each candidate trait, the share that ended
unfinished (``partial: true``) and the median delivery minutes, with and
without it. For a new issue it estimates minutes from past deliveries on the
same modules and warns. It reads nothing itself: the caller hands in records,
files and each module's reach in the module graph.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from statistics import median
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

#: Above this estimate the issue check warns.
WARN_MINUTES = 20.0
#: A module whose change reaches more modules than this counts as far-reaching.
FAR_REACH = 20
#: The fewest issues a trait figure needs before it may name a warning.
MIN_ISSUES = 3
#: More expected files than this is a candidate trait.
MANY_FILES = 4
#: This many criteria or more is a candidate trait.
MANY_CRITERIA = 3
#: How many of the most touched files count as hotspots.
HOTSPOTS = 10


@dataclass(frozen=True)
class Issue:
    """What an issue says about its own size, and the files it touches."""

    criteria: int
    expected: tuple[str, ...]
    touched: tuple[str, ...] = ()


@dataclass(frozen=True)
class Delivery:
    """One past delivery: its issue, how long it ran, and whether it ended unfinished."""

    issue: str
    minutes: float
    partial: bool
    facts: Issue


@dataclass(frozen=True)
class Figure:
    """One trait's numbers: unfinished share and median minutes, with and without it."""

    trait: str
    share_with: float
    minutes_with: float
    issues_with: int
    share_without: float
    minutes_without: float
    issues_without: int

    @property
    def lift(self) -> float:
        """How much the trait raises the unfinished share."""
        return self.share_with - self.share_without


@dataclass(frozen=True)
class Context:
    """What a trait needs beyond the issue: module reach and the hotspot files."""

    reach: Mapping[str, int]
    hotspots: frozenset[str]


def module_of(path: str) -> str:
    """The dotted module a source path belongs to, or '' for a path outside src/."""
    if not path.startswith("src/") or "/" not in path[4:]:
        return ""
    return ".".join(path[4:].split("/")[:-1])


def modules_of(facts: Issue) -> frozenset[str]:
    """Every module the issue touches, or expects to touch when nothing is touched yet."""
    paths = facts.touched or facts.expected
    return frozenset(name for name in map(module_of, paths) if name)


def reach_of(module: str, reach: Mapping[str, int]) -> int:
    """How many modules a change in ``module`` reaches, by its nearest known parent."""
    parts = module.split(".")
    while parts:
        known = reach.get(".".join(parts))
        if known is not None:
            return known
        parts.pop()
    return 0


def _far(facts: Issue, ctx: Context) -> bool:
    return max((reach_of(name, ctx.reach) for name in modules_of(facts)), default=0) > FAR_REACH


def _contract(facts: Issue, _ctx: Context) -> bool:
    return any(
        "/contracts/" in path or path.endswith("protocol.py") for path in facts.touched or facts.expected
    )


def _hotspot(facts: Issue, ctx: Context) -> bool:
    return bool(ctx.hotspots.intersection(facts.expected))


#: Each candidate trait, by the words a report and a warning use.
TRAITS: dict[str, Callable[[Issue, Context], bool]] = {
    f"more than {MANY_FILES} expected files": lambda facts, _ctx: len(facts.expected) > MANY_FILES,
    f"{MANY_CRITERIA} or more criteria": lambda facts, _ctx: facts.criteria >= MANY_CRITERIA,
    "more than one module touched": lambda facts, _ctx: len(modules_of(facts)) > 1,
    f"a change reaching over {FAR_REACH} modules": _far,
    "a contract changed": _contract,
    "a hotspot file named": _hotspot,
}


def hotspots(deliveries: Iterable[Delivery], count: int = HOTSPOTS) -> frozenset[str]:
    """The files touched by the most past deliveries."""
    tally: dict[str, int] = {}
    for delivery in deliveries:
        for path in set(delivery.facts.touched):
            tally[path] = tally.get(path, 0) + 1
    ranked = sorted(tally, key=lambda path: (-tally[path], path))
    return frozenset(ranked[:count])


def _share(group: Sequence[Delivery]) -> float:
    return sum(delivery.partial for delivery in group) / len(group) if group else 0.0


def _minutes(group: Sequence[Delivery]) -> float:
    return float(median(delivery.minutes for delivery in group)) if group else 0.0


def _issues(group: Sequence[Delivery]) -> int:
    return len({delivery.issue for delivery in group})


def measure(deliveries: Sequence[Delivery], reach: Mapping[str, int]) -> list[Figure]:
    """For each trait, the unfinished share and median minutes with and without it."""
    ctx = Context(reach, hotspots(deliveries))
    figures = []
    for trait, has in TRAITS.items():
        yes = [delivery for delivery in deliveries if has(delivery.facts, ctx)]
        no = [delivery for delivery in deliveries if not has(delivery.facts, ctx)]
        figures.append(
            Figure(trait, _share(yes), _minutes(yes), _issues(yes), _share(no), _minutes(no), _issues(no))
        )
    return figures


def worst_trait(figures: Iterable[Figure]) -> Figure | None:
    """The trait that most raises the unfinished share, on enough issues each side."""
    sound = [f for f in figures if min(f.issues_with, f.issues_without) >= MIN_ISSUES and f.lift > 0]
    return max(sound, key=lambda figure: figure.lift, default=None)


def estimate(facts: Issue, deliveries: Sequence[Delivery]) -> tuple[float, int] | None:
    """Median minutes of past deliveries on the same modules, and how many issues it rests on."""
    mine = modules_of(facts)
    alike = [delivery for delivery in deliveries if mine & modules_of(delivery.facts)]
    if not alike:
        return None
    return _minutes(alike), _issues(alike)


def size_warnings(facts: Issue, deliveries: Sequence[Delivery], reach: Mapping[str, int]) -> list[str]:
    """The reasons a new issue looks too big for one delivery, each with its numbers."""
    warnings = []
    guess = estimate(facts, deliveries)
    if guess is not None and guess[0] > WARN_MINUTES:
        warnings.append(
            f"estimated {guess[0]:.0f} minutes (over {WARN_MINUTES:.0f}), "
            f"from {guess[1]} past issues on the same modules"
        )
    worst = worst_trait(measure(deliveries, reach))
    if worst is not None and TRAITS[worst.trait](facts, Context(reach, hotspots(deliveries))):
        warnings.append(
            f"it has {worst.trait}: {worst.share_with:.0%} of {worst.issues_with} issues with it ended "
            f"unfinished, against {worst.share_without:.0%} of {worst.issues_without} without"
        )
    return warnings


_CRITERION = re.compile(r"^\s*-\s*\[[ xX]\]\s*\d+\.")
_SECTION = re.compile(r"^##\s+(.*?)\s*$")


def issue_of_body(body: str, touched: Iterable[str] = ()) -> Issue:
    """The criteria count and expected files a slice body states."""
    criteria, expected, section = 0, [], ""
    for line in body.splitlines():
        heading = _SECTION.match(line)
        if heading:
            section = heading.group(1).lower()
        elif section == "acceptance criteria" and _CRITERION.match(line):
            criteria += 1
        elif section == "expected files" and line.strip().startswith("- "):
            expected.append(line.strip()[2:].strip().strip("`"))
    return Issue(criteria, tuple(expected), tuple(touched))


def advice(body: str, deliveries: Sequence[Delivery], reach: Mapping[str, int]) -> list[str]:
    """The issue check's size lines for one body: the estimate and any warnings."""
    facts = issue_of_body(body)
    guess = estimate(facts, deliveries)
    lines = [f"  size: estimated {guess[0]:.0f} minutes from {guess[1]} past issues"] if guess else []
    return lines + [f"  size warning: {reason}" for reason in size_warnings(facts, deliveries, reach)]


@dataclass(frozen=True)
class Ending:
    """One ``delivery.ended`` record read from the trace."""

    issue: str
    pr: str
    minutes: float
    partial: bool


def _moment(record: Mapping[str, object]) -> datetime | None:
    try:
        return datetime.fromisoformat(str(record.get("occurred_at") or ""))
    except ValueError:
        return None


def endings_of(records: Iterable[Mapping[str, object]], since: datetime) -> list[Ending]:
    """Each delivery that opened a pull request since ``since``, with its minutes from first record to end."""
    first: dict[str, datetime] = {}
    ends: list[Ending] = []
    for record in records:
        at, attempt = _moment(record), str(record.get("attempt_id") or "")
        if at is None or not attempt:
            continue
        first.setdefault(attempt, at)
        ending = _ending(record, at, first[attempt], since)
        if ending is not None:
            ends.append(ending)
    return ends


def _ending(record: Mapping[str, object], at: datetime, start: datetime, since: datetime) -> Ending | None:
    payload = record.get("payload")
    if record.get("event_type") != "delivery.ended" or not isinstance(payload, dict) or at < since:
        return None
    if not payload.get("pr"):
        return None
    issue = str(record.get("external_id") or payload.get("issue") or "").removeprefix("GH-")
    return Ending(issue, str(payload["pr"]), (at - start).total_seconds() / 60, bool(payload.get("partial")))


__all__ = [
    "Delivery",
    "Ending",
    "Figure",
    "Issue",
    "advice",
    "endings_of",
    "estimate",
    "issue_of_body",
    "measure",
    "size_warnings",
    "worst_trait",
]
