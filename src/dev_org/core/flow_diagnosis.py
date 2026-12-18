"""Why the merge rate fell: the flow-diagnosis playbook as queries (issue #1148).

The seven steps of the flow-diagnosis skill (epic #1146), each a query over
records dev-org already keeps: the trace's events (``follow.jsonl``) and the
engine transcripts' last words. The module only reads; it never changes a
check, and it turns nothing into a fix. Each step either finds causes, finds
the window clear, or says its data is missing, and never guesses.

A finding names its kind (``same-test-fails``, ``engine-stops-early``,
``ran-out-of-time``, ``repicked-with-ready-pr``, ``guard-ended-delivery``,
``lanes-idle``, or ``criteria-<verdict>`` for an attempt its criteria's
verdict refused), the issues and attempts it covers, and its evidence. The
findings come most attempts affected first.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime

from dev_org.core.verdicts import VerdictKind

#: The engine's time for one attempt when the caller names none: 22 minutes.
DEFAULT_BUDGET_S = 22 * 60

#: A draft or empty end under this share of the budget stopped early.
EARLY_SHARE = 0.4

#: A draft or empty end over this share of the budget ran out of time.
LATE_SHARE = 0.9

#: Issues failing on one test before it counts as the test's fault, not theirs.
SEVERAL = 2

#: A test name as pytest prints it: ``tests/test_x.py::test_y``.
_TEST_NAME = re.compile(r"(tests/[\w/.-]+\.py::[\w\[\]\-.]+)")

#: How a guard refusal reads in a delivery's end.
_REFUSED = re.compile(r"\brefused\b", re.IGNORECASE)


@dataclass(frozen=True)
class Finding:
    """One cause: its kind, what it covers, and the evidence that shows it."""

    kind: str
    summary: str
    issues: tuple[int, ...]
    attempts: tuple[str, ...]
    evidence: Mapping[str, object]

    @property
    def weight(self) -> int:
        """How many attempts it covers; an issue counts when no attempt is named."""
        return max(len(self.attempts), len(self.issues))


@dataclass(frozen=True)
class Step:
    """One playbook step: ``found``, ``clear``, or ``missing`` with a reason."""

    number: int
    name: str
    state: str
    note: str


@dataclass(frozen=True)
class Diagnosis:
    """The playbook's answer over one window."""

    since: datetime
    until: datetime
    ends: Mapping[str, int]
    steps: tuple[Step, ...]
    findings: tuple[Finding, ...] = field(default=())


@dataclass(frozen=True)
class _End:
    """One ``delivery.ended`` event, read once."""

    issue: int
    attempt: str
    at: datetime
    outcome: str
    reason: str
    pr: str | None
    verdict: str = ""
    why: tuple[str, ...] = ()


def _verdict(payload: Mapping[str, object]) -> tuple[str, tuple[str, ...]]:
    """The verdict kind that refused the attempt's criteria, and each reason given.

    ``delivery.ended`` lists the criteria left unchecked with the evidence
    line saying why (issue #1117); a refusal with a reason is a verdict, not
    an engine that stopped early (issue #1291).
    """
    items = payload.get("unchecked_criteria")
    reasons = tuple(
        why
        for item in (items if isinstance(items, list) else [])
        if isinstance(item, Mapping) and (why := str(item.get("why") or "").strip())
    )
    if not reasons:
        return "", ()
    kinds = Counter(
        next((kind.value for kind in VerdictKind if why.startswith(kind.label)), "unchecked")
        for why in reasons
    )
    return kinds.most_common(1)[0][0].replace("_", "-"), reasons


def _moment(record: Mapping[str, object]) -> datetime | None:
    try:
        return datetime.fromisoformat(str(record.get("occurred_at") or ""))
    except ValueError:
        return None


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    value = record.get("payload")
    return value if isinstance(value, Mapping) else {}


def _issue(record: Mapping[str, object]) -> int | None:
    payload = _payload(record)
    for raw in (payload.get("external_id"), payload.get("issue"), record.get("task_id")):
        digits = re.sub(r"\D", "", str(raw or ""))
        if digits:
            return int(digits)
    return None


def _outcome(payload: Mapping[str, object]) -> str:
    """How an attempt ended: ``ready``, ``draft``, ``not-started`` or ``no-pr``."""
    if payload.get("step") == "start":
        return "not-started"
    if payload.get("pr_opened") and not payload.get("draft") and not payload.get("partial"):
        return "ready"
    if payload.get("pr_opened"):
        return "draft"
    return "no-pr"


def _end(record: Mapping[str, object]) -> _End | None:
    issue, at = _issue(record), _moment(record)
    if issue is None or at is None:
        return None
    payload = _payload(record)
    attempt = str(record.get("attempt_id") or payload.get("attempt_id") or "")
    pr = payload.get("pr")
    reason = str(payload.get("reason") or "")
    return _End(issue, attempt, at, _outcome(payload), reason, str(pr) if pr else None, *_verdict(payload))


def _words(end: _End, last_words: Mapping[str, str]) -> str | None:
    """The transcript's last words for an end, keyed by its attempt or by its issue."""
    return last_words.get(end.attempt) or last_words.get(str(end.issue))


def _of(records: Iterable[Mapping[str, object]], kind: str) -> list[Mapping[str, object]]:
    return [record for record in records if record.get("event_type") == kind]


def _in(records: list[Mapping[str, object]], since: datetime, until: datetime) -> list[Mapping[str, object]]:
    return [r for r in records if (at := _moment(r)) is not None and since <= at <= until]


def _finding(kind: str, summary: str, ends: list[_End], evidence: Mapping[str, object]) -> Finding:
    issues = tuple(sorted({end.issue for end in ends}))
    attempts = tuple(end.attempt for end in ends if end.attempt)
    return Finding(kind, summary, issues, attempts, evidence)


def _starts(records: list[Mapping[str, object]]) -> dict[str, datetime]:
    """The first moment each attempt shows in the trace."""
    first: dict[str, datetime] = {}
    for record in records:
        attempt, at = str(record.get("attempt_id") or ""), _moment(record)
        if attempt and at is not None and (attempt not in first or at < first[attempt]):
            first[attempt] = at
    return first


def _durations(records: list[Mapping[str, object]], ends: list[_End]) -> dict[str, int]:
    starts = _starts(records)
    return {e.attempt: int((e.at - starts[e.attempt]).total_seconds()) for e in ends if e.attempt in starts}


def issue_durations(records: Iterable[Mapping[str, object]], issue: int) -> list[int]:
    """How long each unfinished attempt of one issue ran, in seconds, oldest first (issue #1539)."""
    every = list(records)
    ends = [e for r in _of(every, "delivery.ended") if (e := _end(r)) and e.issue == issue]
    unfinished = sorted((e for e in ends if e.outcome in {"draft", "no-pr"}), key=lambda e: e.at)
    durations = _durations(every, unfinished)
    return [durations[e.attempt] for e in unfinished if e.attempt in durations]


def _step_durations(
    records: list[Mapping[str, object]],
    ends: list[_End],
    budget_s: int,
    last_words: Mapping[str, str],
) -> tuple[list[Step], list[Finding]]:
    """Steps 2 and 4: whether the engine ran out of time or stopped by itself."""
    unfinished = [end for end in ends if end.outcome in {"draft", "no-pr"}]
    durations = _durations(records, unfinished)
    if not durations:
        why = (
            "no draft or empty end in the window" if not unfinished else "no attempt's start is in the trace"
        )
        state = "clear" if not unfinished else "missing"
        return [
            Step(2, "durations", state, why),
            Step(4, "transcripts", "clear", "no engine stopped early"),
        ], []
    early = [
        e for e in unfinished if e.attempt in durations and durations[e.attempt] < budget_s * EARLY_SHARE
    ]
    late = [e for e in unfinished if e.attempt in durations and durations[e.attempt] >= budget_s * LATE_SHARE]
    findings = _refused_on_criteria([e for e in early if e.verdict])
    stopped = [e for e in early if not e.verdict]
    if stopped:
        words = {e.attempt: w for e in stopped if (w := _words(e, last_words))}
        evidence = {
            "count": len(stopped),
            "budget_s": budget_s,
            "durations_s": {e.attempt: durations[e.attempt] for e in stopped},
            "last_words": words,
        }
        summary = f"{len(stopped)} attempts ended unfinished well under the engine's {budget_s // 60} minutes"
        findings.append(_finding("engine-stops-early", summary, stopped, evidence))
    if late:
        evidence = {
            "count": len(late),
            "budget_s": budget_s,
            "durations_s": {e.attempt: durations[e.attempt] for e in late},
        }
        findings.append(
            _finding("ran-out-of-time", f"{len(late)} attempts ran to the engine's time", late, evidence)
        )
    step2 = Step(
        2, "durations", "found" if findings else "clear", f"{len(durations)} unfinished attempts timed"
    )
    return [step2, _transcript_step(early, last_words)], findings


def _refused_on_criteria(refused: list[_End]) -> list[Finding]:
    """Attempts ended early on criteria a verdict refused: one finding per verdict kind."""
    by_kind: dict[str, list[_End]] = defaultdict(list)
    for end in refused:
        by_kind[end.verdict].append(end)
    return [
        _finding(
            f"criteria-{kind}",
            f"{len(ends)} attempts ended with criteria the verdict left {kind.replace('-', ' ')}",
            ends,
            {
                "count": len(ends),
                "verdict": kind,
                "why": {e.attempt or str(e.issue): list(e.why) for e in ends},
            },
        )
        for kind, ends in sorted(by_kind.items())
    ]


def _transcript_step(early: list[_End], last_words: Mapping[str, str]) -> Step:
    if not early:
        return Step(4, "transcripts", "clear", "no engine stopped early")
    read = [e for e in early if _words(e, last_words)]
    if not read:
        return Step(4, "transcripts", "missing", "no transcript found for the attempts that stopped early")
    return Step(4, "transcripts", "found", f"read the last words of {len(read)} of {len(early)} attempts")


def _step_tests(ends: list[_End]) -> tuple[Step, list[Finding]]:
    """Step 3: one failing test named by several issues' ends."""
    by_test: dict[str, list[_End]] = defaultdict(list)
    for end in ends:
        for name in set(_TEST_NAME.findall(end.reason)):
            by_test[name].append(end)
    findings = [
        _finding(
            "same-test-fails",
            f"{name} failed on {len({e.issue for e in hit})} issues; run it on main",
            hit,
            {"test": name, "count": len(hit)},
        )
        for name, hit in sorted(by_test.items())
        if len({end.issue for end in hit}) >= SEVERAL
    ]
    if not by_test:
        return Step(3, "same test", "missing", "no end in the window names a failing test"), []
    return Step(
        3, "same test", "found" if findings else "clear", f"{len(by_test)} failing tests named"
    ), findings


def _step_repicks(
    records: list[Mapping[str, object]], since: datetime, until: datetime
) -> tuple[Step, list[Finding]]:
    """Step 5: an issue picked again while its PR was ready."""
    picks = _in(_of(records, "loop.picked"), since, until)
    if not picks:
        return Step(5, "re-picks", "missing", "no pick in the window"), []
    ready: dict[int, list[_End]] = defaultdict(list)
    for end in filter(None, map(_end, _of(records, "delivery.ended"))):
        if end.outcome == "ready":
            ready[end.issue].append(end)
    hits: dict[int, list[str]] = defaultdict(list)
    for pick in picks:
        issue, at = _issue(pick), _moment(pick)
        before = [end for end in ready.get(issue or 0, []) if at is not None and end.at < at]
        if issue is not None and before:
            hits[issue].append(f"picked {at.isoformat() if at else '?'} with PR #{before[-1].pr} ready")
    findings = [
        Finding(
            "repicked-with-ready-pr",
            f"issue #{issue} picked again with a ready PR",
            (issue,),
            (),
            {"picks": lines},
        )
        for issue, lines in sorted(hits.items())
    ]
    return Step(5, "re-picks", "found" if findings else "clear", f"{len(picks)} picks read"), findings


def _step_guard(ends: list[_End]) -> tuple[Step, list[Finding]]:
    """Step 6: a guard refusal that ended a delivery instead of being told to the engine."""
    refused = [end for end in ends if end.outcome != "not-started" and _REFUSED.search(end.reason)]
    if not refused:
        return Step(6, "guard", "clear", "no delivery ended on a refusal"), []
    evidence = {
        "count": len(refused),
        "reasons": {e.attempt or str(e.issue): e.reason[:200] for e in refused},
    }
    finding = _finding(
        "guard-ended-delivery", f"{len(refused)} deliveries ended on a guard refusal", refused, evidence
    )
    return Step(6, "guard", "found", f"{len(refused)} refusals"), [finding]


def _step_lanes(window: list[Mapping[str, object]]) -> tuple[Step, list[Finding]]:
    """Step 7: lanes left idle for want of a place, or waiting on a restart."""
    no_place = _of(window, "loop.no_place")
    waits = _of(window, "loop.restart_wait")
    if not no_place and not waits:
        return Step(7, "lanes", "clear", "no lane waited for a place or a restart"), []
    resources = Counter(str(_payload(r).get("resource") or "unknown") for r in no_place)
    waited = sum(
        int(str(_payload(r).get("waited_for_s") or 0))
        for r in waits
        if str(_payload(r).get("waited_for_s") or "0").isdigit()
    )
    issues = tuple(sorted({i for r in no_place if (i := _issue(r)) is not None}))
    evidence = {
        "no_place": len(no_place),
        "resources": dict(resources),
        "restart_waits": len(waits),
        "restart_waited_s": waited,
    }
    summary = f"lanes idle: {len(no_place)} picks found no place, {len(waits)} restart waits"
    return Step(7, "lanes", "found", summary), [Finding("lanes-idle", summary, issues, (), evidence)]


def diagnose(
    records: Iterable[Mapping[str, object]],
    *,
    since: datetime,
    until: datetime,
    budget_s: int = DEFAULT_BUDGET_S,
    last_words: Mapping[str, str] | None = None,
) -> Diagnosis:
    """Run the seven steps over the window and return the findings, heaviest first.

    ``records`` are the trace's events (older ones too: a re-pick needs the
    ready PR that came before the window); ``last_words`` maps an attempt id,
    or an issue number, to its transcript's last assistant message.
    """
    every = list(records)
    window = _in(every, since, until)
    ends = [end for end in map(_end, _of(window, "delivery.ended")) if end is not None]
    tally = dict(Counter(end.outcome for end in ends))
    if not every:
        missing = tuple(Step(n, "trace", "missing", "the trace has no events") for n in range(1, 8))
        return Diagnosis(since, until, tally, missing)
    step1 = Step(
        1,
        "ends",
        "found" if ends else "missing",
        f"{len(ends)} attempts ended" if ends else "no end in the window",
    )
    timed, timed_findings = _step_durations(every, ends, budget_s, last_words or {})
    tests, test_findings = _step_tests(ends)
    repicks, repick_findings = _step_repicks(every, since, until)
    guard, guard_findings = _step_guard(ends)
    lanes, lane_findings = _step_lanes(window)
    findings = [*test_findings, *timed_findings, *repick_findings, *guard_findings, *lane_findings]
    findings.sort(key=lambda finding: -finding.weight)
    steps = sorted([step1, *timed, tests, repicks, guard, lanes], key=lambda step: step.number)
    return Diagnosis(since, until, tally, tuple(steps), tuple(findings))


__all__ = ["DEFAULT_BUDGET_S", "Diagnosis", "Finding", "Step", "diagnose"]
