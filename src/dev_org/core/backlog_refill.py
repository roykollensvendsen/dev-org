"""Backlog refill: keep a stock of free ready issues for the delivery lanes.

Issue #1520: lanes stood free because few ready issues were takeable. The
rule is just-in-time breakdown with a buffer. When the free ready issues
number fewer than twice the lanes, the next slices from the open epics are
filed, in priority order, skipping any slice whose expected files collide
with work in flight, an open pull request, or another free ready issue.
Among slices of equal priority, the one touching the most-contended file
comes first, because splitting it frees the most later work.

The core only decides *which* slices to file. Where candidates come from
and how an issue is created are the caller's callables (ADR-DEV-012).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

from dev_org.core.board import BoardIssue, eligible, expected_files, lane_files, slice_reasons
from dev_org.core.labels import TYPE_DELIVERY_LABEL
from dev_org.core.slice_parser import CRITERIA_MAX, FILES_MAX, TITLE_MAX, parse_body

#: How many free ready issues the stock holds per lane.
STOCK_PER_LANE = 2
READY_LABEL = "ready"
REFILL_EVENT = "backlog.refilled"

Emit = Callable[[str, dict[str, object]], None]
FileIssue = Callable[["Candidate"], str]


@dataclass(frozen=True)
class Candidate:
    """One slice an open epic could be broken into next."""

    epic: str
    title: str
    body: str
    priority: int = 3

    @property
    def labels(self) -> frozenset[str]:
        """The labels the slice is filed with: a delivery, its priority, and ``ready``."""
        return frozenset({TYPE_DELIVERY_LABEL, f"prio:{self.priority}", READY_LABEL})

    def as_issue(self) -> BoardIssue:
        """The slice as the board would hold it once filed, for the ready-check verdict."""
        return BoardIssue("new", self.title, labels=self.labels, body=self.body)

    @property
    def files(self) -> frozenset[str]:
        """The files the slice's ``## Expected files`` list names."""
        return expected_files(self.body)


@dataclass(frozen=True)
class RefillPlan:
    """What one refill decided: the slices to file and the ones passed over."""

    target: int
    free: int
    chosen: tuple[Candidate, ...] = ()
    passed_over: tuple[tuple[Candidate, str], ...] = field(default=())


def triage_holds(candidate: Candidate) -> str | None:
    """Why the triage would hold the drafted slice once filed, or None when it would not.

    Issue #1557: the first refilled issue carried four criteria and was held
    with ``needs:split``, because ready-check does not count criteria while
    the triage does (BOARD-R5). The refill now applies the triage's own counts.
    """
    parsed = parse_body(candidate.body)
    if len(parsed.criteria) > CRITERIA_MAX:
        return f"{len(parsed.criteria)} criteria, at most {CRITERIA_MAX}"
    if len(candidate.title) > TITLE_MAX:
        return f"a title of {len(candidate.title)} characters, at most {TITLE_MAX}"
    if len(parsed.expected_files) > FILES_MAX:
        return f"{len(parsed.expected_files)} expected files, at most {FILES_MAX}"
    if any(fault.code == "no_depends" for fault in parsed.faults):
        return "no Depends on list"
    return None


def free_ready(issues: Iterable[BoardIssue], in_flight_files: Iterable[str]) -> list[BoardIssue]:
    """The issues the loop's select could pick now: eligible, and clear of work in flight.

    Issue #1544: the refill once counted 3 free issues while the select found
    none, because it kept its own looser test. It now asks the select's own
    gate (``eligible``) and its own overlap rule (``lane_files``).
    """
    busy = frozenset(in_flight_files)
    return [issue for issue in issues if eligible(issue) is None and not (lane_files(issue) & busy)]


def contention(issues: Iterable[BoardIssue], pr_files: Iterable[Iterable[str]] = ()) -> Counter[str]:
    """How many open issues and open pull requests name each file."""
    counts: Counter[str] = Counter()
    for issue in issues:
        counts.update(expected_files(issue.body))
    for files in pr_files:
        counts.update(frozenset(files))
    return counts


def _order(candidates: Sequence[Candidate], counts: Counter[str]) -> list[Candidate]:
    def key(pair: tuple[int, Candidate]) -> tuple[int, int, int]:
        index, candidate = pair
        hottest = max((counts[name] for name in candidate.files), default=0)
        return (candidate.priority, -hottest, index)

    return [candidate for _, candidate in sorted(enumerate(candidates), key=key)]


def plan_refill(
    issues: Sequence[BoardIssue],
    candidates: Sequence[Candidate],
    *,
    lanes: int,
    in_flight_files: Iterable[str] = (),
    pr_files: Sequence[Iterable[str]] = (),
) -> RefillPlan:
    """Choose the slices that bring the free ready stock up to twice the lanes."""
    busy = frozenset(in_flight_files)
    free = free_ready(issues, busy)
    target = STOCK_PER_LANE * lanes
    if len(free) >= target:
        return RefillPlan(target=target, free=len(free))
    prs = frozenset().union(*(frozenset(files) for files in pr_files))
    taken: set[str] = set().union(*(expected_files(issue.body) for issue in free))
    chosen: list[Candidate] = []
    passed: list[tuple[Candidate, str]] = []
    for candidate in _order(candidates, contention(issues, pr_files)):
        if len(free) + len(chosen) >= target:
            break
        files = candidate.files
        unready = slice_reasons(candidate.as_issue(), issues)
        held = triage_holds(candidate)
        if unready:
            passed.append((candidate, f"it fails ready-check: {unready[0]}"))
        elif held:
            passed.append((candidate, f"the triage would hold it: {held}"))
        elif files & busy:
            passed.append((candidate, "its files overlap a delivery in flight"))
        elif files & prs:
            passed.append((candidate, "its files overlap an open pull request"))
        elif files & taken:
            passed.append((candidate, "its files overlap another free ready issue"))
        else:
            chosen.append(candidate)
            taken |= files
    return RefillPlan(target=target, free=len(free), chosen=tuple(chosen), passed_over=tuple(passed))


def refill(
    plan: RefillPlan, file_issue: FileIssue, emit: Emit, *, already_done: Sequence[Candidate] = ()
) -> list[str]:
    """File a plan's slices and write one ``backlog.refilled`` event; return the new numbers.

    ``file_issue`` creates the slice as a ``ready`` issue; the caller checks
    it with ``dev-org ready-check`` before labelling it. ``already_done``
    names the slices the source dropped because main already holds their
    target (issue #1531).
    """
    if not plan.chosen and not plan.passed_over and not already_done:
        return []
    filed = [file_issue(candidate) for candidate in plan.chosen]
    emit(
        REFILL_EVENT,
        {
            "target": plan.target,
            "free": plan.free,
            "filed": [
                {"external_id": number, "epic": c.epic, "title": c.title}
                for number, c in zip(filed, plan.chosen, strict=True)
            ],
            "passed_over": [{"epic": c.epic, "title": c.title, "why": why} for c, why in plan.passed_over],
            "already_done": [{"epic": c.epic, "title": c.title} for c in already_done],
        },
    )
    return filed
