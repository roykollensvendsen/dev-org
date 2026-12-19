"""Each started issue's way through the flow, read from the loop's trace (issue #1824).

The owner follows every started issue until its work is in main. This reader
walks the trace over the issue's whole history and places it at one of five
steps: queued, working, checks, merge queue, main. A visit to a step is counted
by the move into it, so the visits at a step always equal the moves into it;
each move back carries the reason it went back. It is the approved demo's
``flow_build.py`` with the 24-hour window removed, as a pure function.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

STEPS = ("queued", "working", "checks", "merge queue", "main")
#: Trace events about a pull request and the step each one moves its issue to.
PR_STEP = {
    "delivery.waiting_on_ci": ("checks", ""),
    "delivery.ready_on_ci": ("checks", ""),
    "merge.conflict_returned": ("checks", "conflict with main"),
    "ci.red_swept": ("queued", "checks failed"),
    "pr.merged": ("main", ""),
    "merge.armed": ("merge queue", ""),
    "merge.waits_for_likeness": ("merge queue", ""),
}
#: Words in a delivery's end reason and the short reason a reader sees.
BACK_WORDS = (
    ("draft", "out of time"),
    ("No commits between", "nothing new"),
    ("pr-body check", "PR text refused"),
    ("conflict", "conflict with main"),
)


@dataclass(frozen=True)
class Back:
    """A way an issue went back in the flow, how often, and why."""

    frm: str
    to: str
    why: str
    times: int


@dataclass
class IssueFlow:
    """Where one started issue stands and how it got there."""

    issue: int
    step: str
    since: str
    visits: dict[str, int] = field(default_factory=dict)
    moves_in: dict[str, int] = field(default_factory=dict)
    backs: list[Back] = field(default_factory=list)

    @property
    def tries(self) -> int:
        """How often the issue was worked on."""
        return self.visits.get("working", 0)


def back_reason(reason: str) -> str:
    """The short reason for a delivery that ended without a pull request."""
    for words, short in BACK_WORDS:
        if words in reason:
            return short
    return "no PR"


def _payload(record: dict[str, object]) -> dict[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


def _issue(record: dict[str, object]) -> int | None:
    task = str(record.get("task_id") or "")
    number = task.removeprefix("t-GH-")
    return int(number) if task.startswith("t-GH-") and number.isdigit() else None


def _steps(records: list[dict[str, object]]) -> dict[int, list[tuple[str, str, str]]]:
    """Each issue's moves as (time, step, why), from the trace in any order."""
    issue_of_pr: dict[str, int] = {}
    seq: dict[int, list[tuple[str, str, str]]] = defaultdict(list)
    pr_events: list[tuple[str, str, str]] = []
    for record in records:
        when, kind, payload = str(record.get("occurred_at") or ""), record.get("event_type"), _payload(record)
        number, pr = _issue(record), str(payload.get("pr") or "")
        if kind == "loop.picked" and number:
            seq[number].append((when, "working", ""))
        elif kind == "delivery.ended" and number:
            reason = str(payload.get("reason") or "")
            if pr:
                issue_of_pr[pr] = number
            opened = bool(pr) and "opened a pull request" in reason
            seq[number].append((when, "checks", "") if opened else (when, "queued", back_reason(reason)))
        elif kind in PR_STEP and pr:
            pr_events.append((when, str(kind), pr))
    for when, kind, pr in pr_events:
        if pr in issue_of_pr:
            step, why = PR_STEP[kind]
            seq[issue_of_pr[pr]].append((when, step, why))
    return seq


def _untold(prev: str, step: str) -> str:
    """The reason for a move back that the trace did not give."""
    if prev == "main":
        return "next part"
    if step == "checks":
        return "updated, checked again"
    return "draft continued" if step == "working" else "picked again"


def walk(issue: int, moves: list[tuple[str, str, str]]) -> IssueFlow:
    """One issue's flow from its moves: every visit comes in by a move."""
    moves = sorted(moves)
    visits: dict[str, int] = defaultdict(int)
    moves_in: dict[str, int] = defaultdict(int)
    visits["queued"] = moves_in["queued"] = 1  # every issue starts by moving into the queue
    backs: dict[tuple[str, str, str], int] = defaultdict(int)
    prev = "queued"
    for _, step, why in moves:
        if step == prev:
            continue  # a new commit or another look at the same step is not a new visit
        visits[step] += 1
        moves_in[step] += 1
        if STEPS.index(step) <= STEPS.index(prev):
            backs[(prev, step, why or _untold(prev, step))] += 1
        prev = step
    since = moves[-1][0] if moves else ""
    ordered = sorted(backs.items(), key=lambda kv: -kv[1])
    return IssueFlow(
        issue, prev, since, dict(visits), dict(moves_in), [Back(f, t, w, k) for (f, t, w), k in ordered]
    )


def started(records: list[dict[str, object]], *, now: datetime) -> list[IssueFlow]:
    """Every started issue not yet in main, and those in main for under an hour."""
    hour_ago = (now - timedelta(hours=1)).isoformat()
    flows = [walk(n, moves) for n, moves in _steps(records).items()]
    shown = [f for f in flows if f.step != "main" or f.since >= hour_ago]
    return sorted(shown, key=lambda f: (STEPS.index(f.step), f.since))
