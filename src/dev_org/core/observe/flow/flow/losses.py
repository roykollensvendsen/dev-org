"""Add up, by cause, what stopped work over the last 14 days (issue #4500).

From 11 to 25 December dev-org gave issues to the owner 46 times because it
read "this needs no split" as a failed split; each stop looked small and no
watch saw the sum. :func:`losses` reads the trace's stops and sorts each into
a kind (a failed attempt, a draft left unready, a waiting draft that CI
failed, a failed split, a hold, a conflict, checks that failed again, a pull
request closed unmerged, a lane that stood idle) and, within the kind, by its
message with numbers and names taken out. A stop of no known kind is counted
as ``unknown``, never left out. A draft that waits on CI is no stop unless CI
then fails it (issue #4618). The function is pure: the caller reads the trace
and hands in the board's open issues.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.stale_quality import moment

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

    Record = Mapping[str, object]

#: How far back one sum reads; the change compares with the same span before it.
WINDOW = timedelta(days=14)

#: How many example messages each cause keeps.
EXAMPLES = 5

#: Each kind of stop, by the trace events that record it.
KINDS: dict[str, tuple[str, ...]] = {
    "attempt_failed": ("loop.failed", "delivery.ended"),
    "draft_failed_on_ci": ("delivery.ci_red",),
    "split_failed": ("split.proposal_refused", "loop.split_proposal_failed", "backlog.groom_failed"),
    "hold": ("backlog.groom_held", "flow.same_test_held", "loop.lane_held", "ci.same_failure_twice_held"),
    "conflict": (
        "merge.conflict_returned",
        "merge.conflict_unplaced",
        "merge.rebase_blocked",
        "merge.conflict_given_up",
    ),
    "checks_failed_again": ("ci.failed_again",),
    "closed_unmerged": ("merge.superseded_closed", "merge.dead_draft_closed", "delivery.draft_closed"),
    "lane_idle": ("flow.idle_ended",),
}

#: The kind of a ``delivery.ended`` that did open its pull request, but left it as a draft.
DRAFT_LEFT = "draft_left"

#: The ``draft_reason`` of a draft left to CI on purpose, as ``core/ready_on_ci.py`` writes it.
WAITING_ON_CI = "waiting on CI"

#: The kind of a stop no table entry names.
UNKNOWN = "unknown"

#: An event of no known kind still counts as a stop when its name ends so.
_STOP_ENDINGS = ("_failed", "_refused", "_held", "_gave_up", "_given_up")

#: Events that end like a stop but only route work: an engine refused here leaves the
#: issue waiting for another engine's lane, so no work is lost (issue #4947).
ROUTING_NOTES = frozenset({"loop.engine_refused"})

_BY_EVENT = {event: kind for kind, events in KINDS.items() for event in events}

#: The events that say a stopped issue is moving again.
RESUMED = ("loop.picked", "pr.merged")

#: The event that says which engine took an issue.
ENGINE_CHOSEN = "loop.engine_chosen"

#: The event that says CI failed a draft it was judging.
CI_RED = "delivery.ci_red"

#: The note that a rerun head failed again, and the hand-back that gives the engine
#: its turn on the same run; a note so answered is no stop (issue #5607).
FAILED_AGAIN = "ci.failed_again"
HANDBACK = "ci.handback"

#: A conflict return names git's hunks, so each return keeps its own words (issue #5317).
_MESSAGE_KEYS = (
    "reasons",
    "error",
    "reason",
    "draft_reason",
    "blocker",
    "check",
    "kind",
    "hunks",
    "messages",
)

#: The events that close a pull request unmerged, which ends the stops it still had.
CLOSED = KINDS["closed_unmerged"]

#: The returns that, repeated on one head with the same hunks, are one stop (issue #5317).
REPEATS = frozenset(KINDS["conflict"])

#: Holds the loop writes again on every look while the machine stays busy: while the
#: issue still waits, each new one is the same wait, whatever load it read (issue #5897).
HELD_AGAIN = frozenset({"loop.lane_held"})

_NAMES = (
    (re.compile(r"https?://\S+"), "<url>"),
    (re.compile(r"`[^`]*`|\"[^\"]*\"|'[^']*'"), "<name>"),
    (re.compile(r"\S*[/:]\S*[/:.]\S*"), "<path>"),
    (re.compile(r"\b[0-9a-f]{7,40}\b"), "<sha>"),
    (re.compile(r"#?\d+(\.\d+)?"), "<n>"),
    (re.compile(r"\s+"), " "),
)


def is_stop(event: str) -> bool:
    """Whether a trace event is a stop: one of :data:`KINDS`, or a name that ends like a failure.

    A routing note of :data:`ROUTING_NOTES` is never one, whatever its name ends with.
    """
    if event in ROUTING_NOTES:
        return False
    return event in _BY_EVENT or event.endswith(_STOP_ENDINGS)


def kind_of(record: Record) -> str:
    """The kind of stop a record holds, or :data:`UNKNOWN`."""
    if _left_draft(record):
        return DRAFT_LEFT
    return _BY_EVENT.get(str(record.get("event_type") or ""), UNKNOWN)


def shape(message: str) -> str:
    """A message with numbers, names, paths and links taken out, so variants match."""
    text = message.strip().lower()
    for pattern, stand_in in _NAMES:
        text = pattern.sub(stand_in, text)
    return text.strip()[:200]


def _payload(record: Record) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


def _text(value: object) -> str:
    if isinstance(value, list):
        return "; ".join(str(item) for item in value)
    if isinstance(value, dict):
        return "; ".join(str(item) for item in value.values())
    return "" if value is None else str(value)


def _failed_checks(failing: object) -> str:
    """CI's failing checks by name, one job's many variants (``checks (3.14, 2)``) named once."""
    names = failing if isinstance(failing, list) else []
    jobs = dict.fromkeys(str(name).partition(" (")[0] for name in names)
    return f"CI failed: {', '.join(jobs) or 'no check named'}"


def message(record: Record) -> str:
    """The stop's own words: a draft's own reason, CI's failing checks, or the first message field."""
    payload = _payload(record)
    if _left_draft(record) and payload.get("draft_reason"):
        return str(payload["draft_reason"])  # ``reason`` says the same of every draft (issue #4618)
    if record.get("event_type") == CI_RED:
        return _failed_checks(payload.get("failing"))
    found = (_text(payload.get(key)) for key in _MESSAGE_KEYS)
    return next((text for text in found if text), str(record.get("event_type") or ""))


def _subject(record: Record) -> str:
    payload = _payload(record)
    raw = payload.get("external_id") or payload.get("issue") or record.get("external_id") or ""
    if not raw and payload.get("pr"):
        return f"pr:{str(payload['pr']).removeprefix('#')}"
    return str(raw).removeprefix("GH-").removeprefix("#")


def _run_of(record: Record) -> str:
    """The red run a note or hand-back names, as the hand-back's review id ``ci-<head>-<run>`` spells it."""
    payload = _payload(record)
    if record.get("event_type") == HANDBACK:
        review = payload.get("review")
        return str(review.get("id") or "") if isinstance(review, dict) else ""
    return f"ci-{payload.get('head_sha') or ''}-{payload.get('run_id') or ''}"


def _answers(handback: Record, note: Record) -> bool:
    """Whether a hand-back gives the engine its turn on the run a failed-again note named."""
    if note.get("event_type") != FAILED_AGAIN:
        return False
    run = _run_of(handback)
    return not run or run == _run_of(note)


def _left_draft(record: Record) -> bool:
    """Whether the record is a delivery that opened its pull request and left it as a draft."""
    payload = _payload(record)
    ended = record.get("event_type") == "delivery.ended"
    return ended and bool(payload.get("pr_opened")) and bool(payload.get("draft"))


def _waits_on_ci(record: Record) -> bool:
    """Whether the record is a delivery whose draft CI has still to judge."""
    return _left_draft(record) and _payload(record).get("draft_reason") == WAITING_ON_CI


def _counts(record: Record) -> bool:
    """Whether a record is a stop by itself; CI's red is one only for a draft that waited on it."""
    event = str(record.get("event_type") or "")
    if event == "delivery.ended":
        opened = bool(_payload(record).get("pr_opened"))
        return not opened or (_left_draft(record) and not _waits_on_ci(record))
    return event != CI_RED and is_stop(event)


@dataclass(frozen=True)
class Stop:
    """One stop read from the trace."""

    at: datetime
    event: str
    kind: str
    message: str
    subject: str
    still_h: float
    engine: str
    model: str
    record: Record


@dataclass
class Cause:
    """Every stop of one kind whose messages share a shape."""

    kind: str
    shape: str
    stops: int = 0
    hours: float = 0.0
    before: int = 0
    engines: Counter[str] = field(default_factory=Counter)
    models: Counter[str] = field(default_factory=Counter)
    examples: list[str] = field(default_factory=list)

    def add(self, stop: Stop) -> None:
        """Count one stop of this cause in the window."""
        self.stops += 1
        self.hours += stop.still_h
        self.engines[stop.engine or "unknown"] += 1
        self.models[stop.model or "unknown"] += 1
        if len(self.examples) < EXAMPLES and stop.message not in self.examples:
            self.examples.append(stop.message)

    def as_dict(self) -> dict[str, object]:
        """The cause as plain JSON."""
        return {
            "kind": self.kind,
            "cause": self.shape,
            "stops": self.stops,
            "hours": round(self.hours, 2),
            "change": self.stops - self.before,
            "engines": dict(self.engines.most_common()),
            "models": dict(self.models.most_common()),
            "examples": list(self.examples),
        }


@dataclass(frozen=True)
class Losses:
    """The sum over one window: each cause, the most stops first, and the unknown share."""

    since: datetime
    until: datetime
    causes: tuple[Cause, ...]

    @property
    def total(self) -> int:
        """Every stop in the window."""
        return sum(cause.stops for cause in self.causes)

    @property
    def unknown_share(self) -> float:
        """The share of stops of no known kind."""
        unknown = sum(cause.stops for cause in self.causes if cause.kind == UNKNOWN)
        return unknown / self.total if self.total else 0.0

    def as_dict(self) -> dict[str, object]:
        """The sum as plain JSON, as ``flow.losses`` and ``dev-org losses --json`` hold it."""
        return {
            "since": self.since.isoformat(),
            "until": self.until.isoformat(),
            "stops": self.total,
            "unknown_share": round(self.unknown_share, 3),
            "causes": [cause.as_dict() for cause in self.causes],
        }


@dataclass
class _Reader:
    """Walks the trace in time order, remembering engines, drafts on CI and stops still waiting to resume."""

    now: datetime
    open_issues: Collection[str] | None
    engines: dict[str, tuple[str, str]] = field(default_factory=dict)
    waiting: dict[str, list[int]] = field(default_factory=dict)
    on_ci: dict[str, str] = field(default_factory=dict)
    raw: list[tuple[Record, datetime, str]] = field(default_factory=list)
    resumed: dict[int, datetime] = field(default_factory=dict)
    pr_issue: dict[str, str] = field(default_factory=dict)
    answered: set[int] = field(default_factory=set)

    def _note(self, event: str, record: Record, subject: str, at: datetime) -> None:
        """Remember the engine that took an issue, and end the stops a resumed subject had."""
        if event == ENGINE_CHOSEN:
            payload = _payload(record)
            self.engines[subject] = (str(payload.get("engine") or ""), str(payload.get("model") or ""))
        pr = str(_payload(record).get("pr") or "").removeprefix("#")
        if pr:
            self._note_pr(event, record, subject, pr)
        if event in RESUMED:
            self._resume_issue(subject, at)
        if pr and event in CLOSED:
            self._resume(f"pr:{pr}", at)

    def _note_pr(self, event: str, record: Record, subject: str, pr: str) -> None:
        """Remember the issue a pull request delivers, and take back the notes its hand-back answers."""
        if not subject.startswith("pr:"):
            self.pr_issue[pr] = subject
        if event == HANDBACK:
            self._answer(record, f"pr:{pr}")

    def _answer(self, handback: Record, subject: str) -> None:
        """Take back the failed-again notes on the run this hand-back gives the engine (issue #5607)."""
        waiting = self.waiting.get(subject, [])
        notes = {index for index in waiting if _answers(handback, self.raw[index][0])}
        self.answered |= notes
        self.waiting[subject] = [index for index in waiting if index not in notes]

    def _resume_issue(self, subject: str, at: datetime) -> None:
        """End the stops of a resumed issue and of every pull request the trace says delivers it."""
        self._resume(subject, at)
        for pr in [pr for pr, issue in self.pr_issue.items() if issue == subject]:
            self._resume(f"pr:{pr}", at)

    def _resume(self, subject: str, at: datetime) -> None:
        for index in self.waiting.pop(subject, []):
            self.resumed[index] = at

    def _repeated(self, record: Record, subject: str) -> bool:
        """Whether a return repeats one its subject still waits on, on the same head with the same hunks.

        A lane hold repeats any lane hold its issue still waits on, so one wait is one stop.
        """
        event = record.get("event_type")
        if event in HELD_AGAIN:
            return self._held_already(str(event), subject)
        if event not in REPEATS:
            return False
        same = (event, _payload(record).get("head"), message(record))
        earlier = (self.raw[index][0] for index in self.waiting.get(subject, []))
        return any((r.get("event_type"), _payload(r).get("head"), message(r)) == same for r in earlier)

    def _held_already(self, event: str, subject: str) -> bool:
        """Whether the subject still waits on an earlier hold of the same event."""
        return any(self.raw[index][0].get("event_type") == event for index in self.waiting.get(subject, []))

    def _failed_on_ci(self, record: Record, subject: str) -> str | None:
        """The issue whose waiting draft this record says CI failed, or None.

        A delivery's end decides afresh whether its pull request waits, and one
        red ends the wait. A draft that did not wait was counted when it was left.
        """
        event, pr = record.get("event_type"), str(_payload(record).get("pr") or "")
        if event == "delivery.ended":
            self.on_ci.pop(pr, None)
            if _waits_on_ci(record):
                self.on_ci[pr] = subject
        return self.on_ci.pop(pr, None) if event == CI_RED else None

    def take(self, record: Record, at: datetime) -> None:
        event = str(record.get("event_type") or "")
        subject = _subject(record)
        if subject:
            self._note(event, record, subject, at)
        failed = self._failed_on_ci(record, subject)
        subject = failed or subject
        if failed is None and subject and self._repeated(record, subject):
            return
        if failed is not None or _counts(record):
            self.raw.append((record, at, subject))
            if subject:
                self.waiting.setdefault(subject, []).append(len(self.raw) - 1)

    def _still(self, index: int, record: Record, at: datetime, subject: str) -> float:
        if str(record.get("event_type")) == "flow.idle_ended":
            return float(str(_payload(record).get("idle_s") or 0)) / 3600
        end = self.resumed.get(index)
        if end is None:
            closed = self.open_issues is not None and subject not in self.open_issues
            closed = closed and not subject.startswith("pr:")
            end = at if closed or not subject else self.now
        return max((end - at).total_seconds(), 0.0) / 3600

    def _issue(self, subject: str) -> str:
        """The issue a ``pr:N`` subject delivers, when the trace named it; else the subject."""
        return self.pr_issue.get(subject.removeprefix("pr:"), subject)

    def stops(self) -> list[Stop]:
        found: list[Stop] = []
        for index, (record, at, subject) in enumerate(self.raw):
            if index in self.answered:
                continue
            event, kind = str(record.get("event_type") or ""), kind_of(record)
            engine, model = self.engines.get(self._issue(subject), ("", ""))
            still = self._still(index, record, at, subject)
            found.append(Stop(at, event, kind, message(record), subject, still, engine, model, record))
        return found


def read_stops(
    records: Sequence[Record], now: datetime, open_issues: Collection[str] | None = None
) -> list[Stop]:
    """Every stop in ``records``, with the hours it stood still and the engine that had its issue.

    A stop stands still until its issue is picked again or merged, or its pull
    request is closed unmerged; a pull request's stop ends with its issue's,
    once the trace has named the issue. One whose issue is no longer open on
    the board stands still for no time, and one still waiting counts until
    ``now``. A return repeated on one head with the same hunks is the same stop,
    as is a lane hold repeated while its issue still waits, and a failed-again
    note that a hand-back answers on the same run is none.
    """
    reader = _Reader(now=now, open_issues=open_issues)
    timed = ((record, moment(record.get("occurred_at"))) for record in records)
    for record, at in sorted(((r, t) for r, t in timed if t is not None), key=lambda pair: pair[1]):
        reader.take(record, at)
    return reader.stops()


def _cause(causes: dict[tuple[str, str], Cause], stop: Stop) -> Cause:
    key = (stop.kind, shape(stop.message))
    return causes.setdefault(key, Cause(kind=key[0], shape=key[1]))


def losses(
    records: Sequence[Record],
    now: datetime,
    open_issues: Collection[str] | None = None,
    window: timedelta = WINDOW,
) -> Losses:
    """The stops of the last ``window`` by cause, each with its change since the window before."""
    since = now - window
    causes: dict[tuple[str, str], Cause] = {}
    for stop in read_stops(records, now, open_issues):
        if since <= stop.at <= now:
            _cause(causes, stop).add(stop)
        elif since - window <= stop.at < since:
            _cause(causes, stop).before += 1
    kept = sorted((c for c in causes.values() if c.stops), key=lambda c: (-c.stops, -c.hours, c.shape))
    return Losses(since=since.astimezone(UTC), until=now.astimezone(UTC), causes=tuple(kept))


__all__ = [
    "DRAFT_LEFT",
    "EXAMPLES",
    "KINDS",
    "ROUTING_NOTES",
    "UNKNOWN",
    "WINDOW",
    "Cause",
    "Losses",
    "Stop",
    "is_stop",
    "kind_of",
    "losses",
    "message",
    "read_stops",
    "shape",
]
