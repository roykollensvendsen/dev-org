"""Why the merge rate fell: the flow-diagnosis playbook as queries (issue #1148).

The seven steps of the flow-diagnosis skill (epic #1146), each a query over
records dev-org already keeps: the trace's events (``follow.jsonl``) and the
engine transcripts' last words. The module only reads; it never changes a
check, and it turns nothing into a fix. Each step either finds causes, finds
the window clear, or says its data is missing, and never guesses.

A finding names its kind (``same-test-fails``, ``engine-stops-early``,
``step-fails`` (issue #2236), ``ran-out-of-time``, ``repicked-with-ready-pr``, ``guard-ended-delivery``,
``lanes-idle``, ``evidence-refused`` for an attempt whose verdict lines
refused its evidence (issue #2521), ``model-calls-fail`` for attempts a failed
model call ended (issue #2665), or ``criteria-<verdict>`` for another
attempt its criteria's verdict left unchecked), the issues and attempts it covers, and its evidence. The
merge side has its own kinds (issue #1623): ``merge-<rule>`` for each rule
the stall watch's ``flow.stalled`` names, and ``merge-skipped-again`` for a
PR the merge pass passed over for one reason on every pass. All findings
come together, most lane or merge minutes lost first.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from dev_org.core.flow.merge_findings import merge_findings
from dev_org.core.flow.model_calls import MODEL_CALLS_FAIL, Cause, FailedCall, failed_calls
from dev_org.core.flow.step_failures import STEP_FAILS, repeated, same_cause, step_of
from dev_org.core.ready_pr_guard import ready_pr_at
from dev_org.core.verdicts import SKIPPED_HERE, VerdictKind

#: The stall watch's rule for one subject skipped again and again; the merge
#: pass's own repeated skips share it (issue #1623).
SKIPPED_AGAIN = "skipped-again"

#: A PR the merge pass passed over, as its message writes it: ``#12 (why)``.
_SKIP = re.compile(r"#(\d+) \(([^)]+)\)")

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

#: An operating-system error in a delivery's end, as Python prints it:
#: ``[Errno 122] Disk quota exceeded``. The machine stopped that attempt,
#: not the engine, so it is no early-stop lesson (issue #2015).
_OS_ERROR = re.compile(r"\[Errno \d+\]")

#: How dev-org ends a delivery whose issue closed or merged meanwhile (issue
#: #1409). dev-org stopped it, not the engine, so it is no early-stop lesson
#: either (issue #2638).
_DONE_ELSEWHERE = re.compile(r"^no new PR for issue #.+; the work stays on its branch$")


@dataclass(frozen=True)
class Finding:
    """One cause: its kind, what it covers, and the evidence that shows it."""

    kind: str
    summary: str
    issues: tuple[int, ...]
    attempts: tuple[str, ...]
    evidence: Mapping[str, object]
    #: The pull requests or issues a merge-side finding covers, as ``PR #n``.
    subjects: tuple[str, ...] = ()
    #: The lane or merge time lost to it, in minutes; the findings rank on it.
    minutes: int = 0

    @property
    def weight(self) -> int:
        """How many attempts it covers; an issue or a subject counts when no attempt is named."""
        return max(len(self.attempts), len(self.issues), len(self.subjects))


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
    reasons = _unchecked_reasons(payload.get("unchecked_criteria"))
    if not reasons:
        return "", ()
    kinds = Counter(_verdict_of(why) for why in reasons)
    return kinds.most_common(1)[0][0].replace("_", "-"), reasons


def _unchecked_reasons(items: object) -> tuple[str, ...]:
    """The non-empty reason given for each unchecked criterion; anything not a list of mappings gives none."""
    entries = items if isinstance(items, list) else []
    reasons = (str(item.get("why") or "").strip() for item in entries if isinstance(item, Mapping))
    return tuple(why for why in reasons if why)


#: Each evidence line's opening word and the verdict it names; skipped-here is its own (issue #1647).
_VERDICT_LABELS = (*((kind.label, kind.value) for kind in VerdictKind), (SKIPPED_HERE, "skipped-here"))


def _verdict_of(why: str) -> str:
    """The verdict a reason line opens with, or ``unchecked`` when it opens with none."""
    return next((value for label, value in _VERDICT_LABELS if why.startswith(label)), "unchecked")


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
    """How an attempt ended: ``ready``, ``draft``, ``not-started``, ``done-elsewhere`` or ``no-pr``."""
    if payload.get("step") == "start":
        return "not-started"
    if _DONE_ELSEWHERE.search(str(payload.get("reason") or "")):
        return "done-elsewhere"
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


def _merges(records: Iterable[Mapping[str, object]]) -> dict[str, datetime]:
    """Each merged pull request's number and the moment of its first ``pr.merged``."""
    merged: dict[str, datetime] = {}
    for record in _of(records, "pr.merged"):
        pr, at = str(_payload(record).get("pr") or "").removeprefix("#"), _moment(record)
        if pr and at is not None and (pr not in merged or at < merged[pr]):
            merged[pr] = at
    return merged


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
    transcripts: Transcripts,
) -> tuple[list[Step], list[Finding]]:
    """Steps 2 and 4: whether the engine ran out of time or stopped by itself."""
    refused, unfinished = _split_refused(ends)
    durations = _durations(records, unfinished)
    if not durations:
        return _untimed(unfinished), _evidence_refused(refused)
    early = _timed_within(unfinished, durations, below=budget_s * EARLY_SHARE)
    late = _timed_within(unfinished, durations, at_least=budget_s * LATE_SHARE)
    findings = [
        *_evidence_refused(refused),
        *_refused_on_criteria([e for e in early if e.verdict]),
        *_stopped_early(early, durations, budget_s, transcripts.words),
        *_ran_out_of_time(late, durations, budget_s),
    ]
    step2 = Step(
        2, "durations", "found" if findings else "clear", f"{len(durations)} unfinished attempts timed"
    )
    return [step2, _transcript_step(early, transcripts)], findings


def _split_refused(ends: list[_End]) -> tuple[list[_End], list[_End]]:
    """The unfinished ends whose evidence the verdict refused, and the rest.

    A refusal is dev-org's own evidence rule whatever the time (issue #2521);
    a dev-org step that failed after the engine is its own finding (issue #2236).
    """
    unfinished = [end for end in ends if end.outcome in {"draft", "no-pr"} and not step_of(end.reason)]
    refused = [end for end in unfinished if _refusals(end)]
    return refused, [end for end in unfinished if end not in refused]


def _split_on_calls(ends: list[_End], calls: Mapping[str, FailedCall]) -> tuple[list[_End], list[_End]]:
    """The unfinished ends a failed model call caused, and every other end."""
    on_a_call = [end for end in ends if end.outcome in {"draft", "no-pr"} and end.attempt in calls]
    return on_a_call, [end for end in ends if end not in on_a_call]


def _model_calls(ends: list[_End], calls: Mapping[str, FailedCall]) -> list[Finding]:
    """The ends a failed model call caused: one finding per model and kind of failure (issue #2665)."""
    by_cause: dict[Cause, list[_End]] = defaultdict(list)
    for end in ends:
        by_cause[calls[end.attempt].cause].append(end)
    return [
        _finding(
            MODEL_CALLS_FAIL,
            cause.summary(len(hit)),
            hit,
            {
                "model": cause.model,
                "failure": cause.failure,
                "count": len(hit),
                "provider_words": {e.attempt: calls[e.attempt].words for e in hit},
            },
        )
        for cause, hit in sorted(by_cause.items())
    ]


def _untimed(unfinished: list[_End]) -> list[Step]:
    """Steps 2 and 4 when nothing was timed: clear with no unfinished end, missing when no start is traced."""
    if not unfinished:
        return [
            Step(2, "durations", "clear", "no draft or empty end left to time"),
            Step(4, "transcripts", "clear", "no engine stopped early"),
        ]
    return [
        Step(2, "durations", "missing", "no attempt's start is in the trace"),
        Step(4, "transcripts", "clear", "no engine stopped early"),
    ]


def _timed_within(
    ends: list[_End], durations: Mapping[str, int], *, below: float = float("inf"), at_least: float = 0
) -> list[_End]:
    """The timed ends whose run lasted at least ``at_least`` seconds and less than ``below``."""
    return [e for e in ends if e.attempt in durations and at_least <= durations[e.attempt] < below]


def _stopped_early(
    early: list[_End], durations: Mapping[str, int], budget_s: int, last_words: Mapping[str, str]
) -> list[Finding]:
    """The early ends the engine stopped itself, not a refusing verdict or a machine error."""
    stopped = [e for e in early if not e.verdict and not _OS_ERROR.search(e.reason)]
    if not stopped:
        return []
    evidence = {
        "count": len(stopped),
        "budget_s": budget_s,
        "durations_s": {e.attempt: durations[e.attempt] for e in stopped},
        "last_words": {e.attempt: w for e in stopped if (w := _words(e, last_words))},
    }
    summary = f"{len(stopped)} attempts ended unfinished well under the engine's {budget_s // 60} minutes"
    return [_finding("engine-stops-early", summary, stopped, evidence)]


def _ran_out_of_time(late: list[_End], durations: Mapping[str, int], budget_s: int) -> list[Finding]:
    """The attempts that ran to the engine's time, with how long each ran; none when none did."""
    if not late:
        return []
    evidence = {
        "count": len(late),
        "budget_s": budget_s,
        "durations_s": {e.attempt: durations[e.attempt] for e in late},
    }
    return [_finding("ran-out-of-time", f"{len(late)} attempts ran to the engine's time", late, evidence)]


#: The words a verdict line uses when dev-org's evidence rules refused an
#: attempt's evidence: a skipped test, a missing one, a test that did not
#: change, or evidence that is a file or a sentence (issue #2521, epic #1277).
REFUSALS = (
    "was skipped",
    "was not found",
    "did not change it",
    "is a file",
    "is a sentence",
    "the checks did not",
)


def _refusals(end: _End) -> tuple[str, ...]:
    """The verdict lines of an end that name a refusal of its evidence."""
    return tuple(why for why in end.why if any(words in why for words in REFUSALS))


def _evidence_refused(refused: list[_End]) -> list[Finding]:
    """Attempts whose evidence the verdict refused, with the lines quoted; none when none were."""
    if not refused:
        return []
    evidence = {
        "count": len(refused),
        "lines": {e.attempt or str(e.issue): list(_refusals(e)) for e in refused},
    }
    summary = f"{len(refused)} attempts ended with evidence dev-org's verdict refused"
    return [_finding("evidence-refused", summary, refused, evidence)]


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


def _step_failures(ends: list[_End]) -> list[Finding]:
    """Unfinished ends whose reason names a dev-org step: one finding per step and reason (issue #2236)."""
    by_cause: dict[tuple[str, str], list[_End]] = defaultdict(list)
    causes: list[tuple[str, str]] = []
    for end in sorted(ends, key=lambda e: e.at):
        step = step_of(end.reason) if end.outcome in {"draft", "no-pr"} else None
        if step is not None:
            causes.append((step, same_cause(end.reason)))
            by_cause[causes[-1]].append(end)
    return [
        _finding(
            STEP_FAILS,
            f'the dev-org step "{step}" failed {len(hit)} times after the engine: "{hit[-1].reason[:200]}"',
            hit,
            {"step": step, "reason": hit[-1].reason, "count": len(hit), "repeated": repeated(causes)},
        )
        for (step, _cause), hit in sorted(by_cause.items())
    ]


@dataclass(frozen=True)
class Transcripts:
    """The transcripts' last words, and the folder looked in for each issue (issue #2444)."""

    words: Mapping[str, str]
    folders: Mapping[str, str]


def _as_transcripts(last_words: Mapping[str, str] | Transcripts | None) -> Transcripts:
    """The caller's last words as transcripts; a bare mapping names no folder."""
    if isinstance(last_words, Transcripts):
        return last_words
    return Transcripts(last_words or {}, {})


def _said(end: _End, transcripts: Transcripts) -> str:
    """One early end's last words, or the folder where no transcript was found."""
    words = _words(end, transcripts.words)
    if words:
        return f'issue #{end.issue}: "{words[:80]}"'
    folder = transcripts.folders.get(str(end.issue)) or "the engine's transcript folder"
    return f"issue #{end.issue}: no transcript at {folder}"


def _transcript_step(early: list[_End], transcripts: Transcripts) -> Step:
    """Step 4: each early end's last words, or the folder it was looked for in."""
    if not early:
        return Step(4, "transcripts", "clear", "no engine stopped early")
    read = [e for e in early if _words(e, transcripts.words)]
    said = "; ".join(_said(e, transcripts) for e in early)
    state = "found" if read else "missing"
    return Step(
        4, "transcripts", state, f"read the last words of {len(read)} of {len(early)} attempts: {said}"
    )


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
    ends: dict[int, list[_End]] = defaultdict(list)
    for end in filter(None, map(_end, _of(records, "delivery.ended"))):
        ends[end.issue].append(end)
    merged = _merges(records)
    hits: dict[int, list[str]] = defaultdict(list)
    for pick in picks:
        issue, at = _issue(pick), _moment(pick)
        if issue is None or at is None:
            continue
        pr = ready_pr_at([(end.at, end.outcome, end.pr) for end in ends.get(issue, [])], at, merged)
        if pr is not None:
            hits[issue].append(f"picked {at.isoformat()} with PR #{pr} ready")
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
    waited = _restart_waited_s(waits)
    issues = tuple(sorted({i for r in no_place if (i := _issue(r)) is not None}))
    evidence = {
        "no_place": len(no_place),
        "resources": dict(resources),
        "restart_waits": len(waits),
        "restart_waited_s": waited,
    }
    summary = f"lanes idle: {len(no_place)} picks found no place, {len(waits)} restart waits"
    return Step(7, "lanes", "found", summary), [Finding("lanes-idle", summary, issues, (), evidence)]


def _restart_waited_s(waits: list[Mapping[str, object]]) -> int:
    """The seconds lanes waited on restarts; a wait not written as whole seconds counts as none."""
    written = (str(_payload(r).get("waited_for_s") or "0") for r in waits)
    return sum(int(seconds) for seconds in written if seconds.isdigit())


def _stall_minutes(
    stalled: Mapping[str, object], every: list[Mapping[str, object]], until: datetime
) -> tuple[str, str, int]:
    """A stall record's rule, subject, and minutes stalled until it recovered or the window ended."""
    payload = _payload(stalled)
    rule, subject = str(payload.get("rule") or "unknown"), str(payload.get("subject") or "?")
    at = _moment(stalled) or until
    age = payload.get("age_seconds")
    start = at - timedelta(seconds=int(age) if isinstance(age, int) else 0)
    recovered = [
        moment
        for r in _of(every, "flow.unstalled")
        if (moment := _moment(r)) is not None
        and at <= moment
        and _payload(r).get("rule") == rule
        and _payload(r).get("subject") == subject
    ]
    end = min([*recovered, until])
    return rule, subject, max(int((end - start).total_seconds() // 60), 0)


def _passed_over(window: list[Mapping[str, object]], until: datetime) -> dict[str, tuple[str, int]]:
    """Each PR the merge pass passed over for one reason on every pass, with that reason and the minutes."""
    passes = sorted(
        ((at, str(_payload(r).get("pass") or "")) for r in _of(window, "loop.merge") if (at := _moment(r))),
        key=lambda item: item[0],
    )
    if len(passes) < SEVERAL:
        return {}
    reasons: dict[str, set[str]] = defaultdict(set)
    seen: Counter[str] = Counter()
    for _at, text in passes:
        for number, why in dict(_SKIP.findall(text)).items():
            reasons[f"PR #{number}"].add(why.strip())
            seen[f"PR #{number}"] += 1
    minutes = int((until - passes[0][0]).total_seconds() // 60)
    return {
        pr: (next(iter(why)), minutes)
        for pr, why in sorted(reasons.items())
        if seen[pr] == len(passes) and len(why) == 1
    }


def _minutes_by_rule(
    every: list[Mapping[str, object]],
    window: list[Mapping[str, object]],
    until: datetime,
    skipped: Mapping[str, tuple[str, int]],
) -> dict[str, dict[str, int]]:
    """Per stall rule, the longest each subject stalled; a PR passed over every pass is skipped-again."""
    minutes: dict[str, dict[str, int]] = defaultdict(dict)
    for stalled in _of(window, "flow.stalled"):
        rule, subject, lost = _stall_minutes(stalled, every, until)
        minutes[rule][subject] = max(lost, minutes[rule].get(subject, 0))
    for pr, (_why, lost) in skipped.items():
        minutes[SKIPPED_AGAIN][pr] = max(lost, minutes[SKIPPED_AGAIN].get(pr, 0))
    return minutes


def _rule_finding(
    rule: str, stalled_minutes: Mapping[str, int], skipped: Mapping[str, tuple[str, int]]
) -> Finding:
    """The merge-side finding for one stall rule; skipped-again also names why each PR was passed over."""
    subjects = tuple(sorted(stalled_minutes))
    evidence: dict[str, object] = {"rule": rule, "stalled_minutes": dict(sorted(stalled_minutes.items()))}
    summary = f"{', '.join(subjects)} stalled on {rule.replace('-', ' ')}"
    if rule == SKIPPED_AGAIN and skipped:
        evidence["reasons"] = {pr: why for pr, (why, _lost) in skipped.items()}
        summary += ": " + "; ".join(f'{pr} "{why}"' for pr, (why, _lost) in skipped.items())
    issues = tuple(sorted(int(s[7:]) for s in subjects if s.startswith("issue #") and s[7:].isdigit()))
    return Finding(f"merge-{rule}", summary, issues, (), evidence, subjects, sum(stalled_minutes.values()))


def _step_merge(
    every: list[Mapping[str, object]], window: list[Mapping[str, object]], until: datetime
) -> tuple[Step, list[Finding]]:
    """Step 8: the merge side, from the stall watch's records and the merge pass's skips (issue #1623)."""
    skipped = _passed_over(window, until)
    minutes = _minutes_by_rule(every, window, until, skipped)
    if not minutes and not _of(window, "loop.merge"):
        return Step(8, "merge", "missing", "no stall and no merge pass in the window"), []
    findings = [_rule_finding(rule, lost, skipped) for rule, lost in sorted(minutes.items())]
    findings += [  # the queue's own stalls (issue #1750), with age and records (issue #2202)
        Finding(s.kind, s.summary, (), (), s.evidence, s.subjects, s.minutes)
        for s in merge_findings(window, until=until, moment=_moment)
    ]
    state = "found" if findings else "clear"
    return Step(8, "merge", state, f"{len(findings)} merge-side causes"), findings


def _lost(finding: Finding, durations: Mapping[str, int]) -> Finding:
    """The finding with its lane minutes: its attempts' run time, or the restart waits for idle lanes."""
    if finding.minutes:
        return finding
    seconds = sum(durations.get(attempt, 0) for attempt in finding.attempts)
    waited = finding.evidence.get("restart_waited_s")
    seconds += waited if isinstance(waited, int) else 0
    return replace(finding, minutes=seconds // 60)


def _step_ends(ends: list[_End], on_a_call: list[_End]) -> Step:
    """Step 1: how many attempts ended, and how many of them on a failed model call."""
    if not ends:
        return Step(1, "ends", "missing", "no end in the window")
    failed = f", {len(on_a_call)} on a failed model call" if on_a_call else ""
    return Step(1, "ends", "found", f"{len(ends)} attempts ended{failed}")


def diagnose(
    records: Iterable[Mapping[str, object]],
    *,
    since: datetime,
    until: datetime,
    budget_s: int = DEFAULT_BUDGET_S,
    last_words: Mapping[str, str] | Transcripts | None = None,
) -> Diagnosis:
    """Run the eight steps over the window and return the findings, heaviest first.

    ``records`` are the trace's events (older ones too: a re-pick needs the
    ready PR that came before the window); ``last_words`` maps an attempt id,
    or an issue number, to its transcript's last assistant message, or is a
    ``Transcripts`` that also names the folder searched for each issue.
    """
    transcripts = _as_transcripts(last_words)
    every = list(records)
    window = _in(every, since, until)
    ends = [end for end in map(_end, _of(window, "delivery.ended")) if end is not None]
    tally = dict(Counter(end.outcome for end in ends))
    if not every:
        missing = tuple(Step(n, "trace", "missing", "the trace has no events") for n in range(1, 9))
        return Diagnosis(since, until, tally, missing)
    calls = failed_calls(every)  # the call may have failed just before the window its end falls in
    on_a_call, other_ends = _split_on_calls(ends, calls)
    step1 = _step_ends(ends, on_a_call)
    timed, timed_findings = _step_durations(every, other_ends, budget_s, transcripts)
    tests, test_findings = _step_tests(ends)
    repicks, repick_findings = _step_repicks(every, since, until)
    guard, guard_findings = _step_guard(other_ends)  # a provider's "connection refused" is no guard
    lanes, lane_findings = _step_lanes(window)
    merge, merge_findings = _step_merge(every, window, until)
    timed_findings += [*_step_failures(other_ends), *_model_calls(on_a_call, calls)]
    delivery = [*test_findings, *timed_findings, *repick_findings, *guard_findings, *lane_findings]
    durations = _durations(every, ends)
    findings = [*(_lost(finding, durations) for finding in delivery), *merge_findings]
    findings.sort(key=lambda finding: (-finding.minutes, -finding.weight))
    steps = sorted([step1, *timed, tests, repicks, guard, lanes, merge], key=lambda step: step.number)
    return Diagnosis(since, until, tally, tuple(steps), tuple(findings))


__all__ = ["DEFAULT_BUDGET_S", "Diagnosis", "Finding", "Step", "Transcripts", "diagnose"]
