"""Add up, by cause, what stopped work over the last 14 days (issue #4500).

From 11 to 25 December dev-org gave issues to the owner 46 times because it
read "this needs no split" as a failed split; each stop looked small and no
watch saw the sum. :func:`losses` reads the trace's stops and sorts each into
a kind (a failed attempt, a failed split, a hold, a conflict, checks that
failed again, a pull request closed unmerged, a lane that stood idle) and,
within the kind, by its message with numbers and names taken out. A stop of
no known kind is counted as ``unknown``, never left out. The function is
pure: the caller reads the trace and hands in the board's open issues.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.flow.stale_quality import moment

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

#: The kind of a stop no table entry names.
UNKNOWN = "unknown"

#: An event of no known kind still counts as a stop when its name ends so.
_STOP_ENDINGS = ("_failed", "_refused", "_held", "_gave_up", "_given_up")

_BY_EVENT = {event: kind for kind, events in KINDS.items() for event in events}

#: The events that say a stopped issue is moving again.
RESUMED = ("loop.picked", "pr.merged")

#: The event that says which engine took an issue.
ENGINE_CHOSEN = "loop.engine_chosen"

_MESSAGE_KEYS = ("reasons", "error", "reason", "draft_reason", "blocker", "check", "kind", "messages")

_NAMES = (
    (re.compile(r"https?://\S+"), "<url>"),
    (re.compile(r"`[^`]*`|\"[^\"]*\"|'[^']*'"), "<name>"),
    (re.compile(r"\S*[/:]\S*[/:.]\S*"), "<path>"),
    (re.compile(r"\b[0-9a-f]{7,40}\b"), "<sha>"),
    (re.compile(r"#?\d+(\.\d+)?"), "<n>"),
    (re.compile(r"\s+"), " "),
)


def is_stop(event: str) -> bool:
    """Whether a trace event is a stop: one of :data:`KINDS`, or a name that ends like a failure."""
    return event in _BY_EVENT or event.endswith(_STOP_ENDINGS)


def kind_of(event: str) -> str:
    """The kind of stop an event records, or :data:`UNKNOWN`."""
    return _BY_EVENT.get(event, UNKNOWN)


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


def message(record: Record) -> str:
    """The stop's own words: the first message field its payload carries."""
    payload = _payload(record)
    found = (_text(payload.get(key)) for key in _MESSAGE_KEYS)
    return next((text for text in found if text), str(record.get("event_type") or ""))


def _subject(record: Record) -> str:
    payload = _payload(record)
    raw = payload.get("external_id") or payload.get("issue") or record.get("external_id") or ""
    if not raw and payload.get("pr"):
        return f"pr:{str(payload['pr']).removeprefix('#')}"
    return str(raw).removeprefix("GH-").removeprefix("#")


def _failed_attempt(record: Record) -> bool:
    """Whether a ``delivery.ended`` is a stop: no pull request, or one left as a draft."""
    payload = _payload(record)
    return not payload.get("pr_opened") or bool(payload.get("draft"))


def _counts(record: Record) -> bool:
    event = str(record.get("event_type") or "")
    if event == "delivery.ended":
        return _failed_attempt(record)
    return is_stop(event)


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
    """Walks the trace in time order, remembering engines and the stops still waiting to resume."""

    now: datetime
    open_issues: Collection[str] | None
    engines: dict[str, tuple[str, str]] = field(default_factory=dict)
    waiting: dict[str, list[int]] = field(default_factory=dict)
    raw: list[tuple[Record, datetime, str]] = field(default_factory=list)
    resumed: dict[int, datetime] = field(default_factory=dict)

    def _note(self, event: str, record: Record, subject: str, at: datetime) -> None:
        """Remember the engine that took an issue, and end the stops a resumed subject had."""
        if event == ENGINE_CHOSEN:
            payload = _payload(record)
            self.engines[subject] = (str(payload.get("engine") or ""), str(payload.get("model") or ""))
        if event in RESUMED:
            for index in self.waiting.pop(subject, []):
                self.resumed[index] = at

    def take(self, record: Record, at: datetime) -> None:
        event = str(record.get("event_type") or "")
        subject = _subject(record)
        if subject:
            self._note(event, record, subject, at)
        if _counts(record):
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

    def stops(self) -> list[Stop]:
        found: list[Stop] = []
        for index, (record, at, subject) in enumerate(self.raw):
            event = str(record.get("event_type") or "")
            engine, model = self.engines.get(subject, ("", ""))
            still = self._still(index, record, at, subject)
            found.append(Stop(at, event, kind_of(event), message(record), subject, still, engine, model))
        return found


def read_stops(
    records: Sequence[Record], now: datetime, open_issues: Collection[str] | None = None
) -> list[Stop]:
    """Every stop in ``records``, with the hours it stood still and the engine that had its issue.

    A stop stands still until its issue is picked again or merged; one whose
    issue is no longer open on the board stands still for no time, and one
    still waiting counts until ``now``.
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
    "EXAMPLES",
    "KINDS",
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
