"""Replay three December stalls through the flow watch, as the loop recorded them (issue #4466, epic #3611).

A supervisor found the stalls of issue #3534, issue #3541 and issue #3606 by
hand. Each file in ``tests/fixtures/flow_replays/`` is cut from the loop's own
trace: no record is moved in time or reworded. What is left out is every field
the watch does not read and every issue that plays no part in the stall. The
older replays use tidied excerpts; these keep the picks, gaps and changing skip
reasons of the real passes.

The replay reads one record at a time on a clock taken from the record. Where a
recorded pass ends, it runs the idle watch and the reliefs the board loop runs.
A trace holds no labels, so :data:`STALLS` adds those that GitHub's label
history shows for that hour.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from dev_org.core.board import BoardIssue
from dev_org.core.flow.idle_relief import ReworkRelief
from dev_org.core.flow.owner_blocker import owner_blocker
from dev_org.core.flow.ready_top_blocker import no_relief_reason
from dev_org.core.flow.top_blocker import top_blocker
from dev_org.core.labels import NEEDS_SPLIT_LABEL, READY_LABEL
from dev_org.core.stall.idle import IdleWatch
from dev_org.loop_wiring.flow_watch import ready_blocker_watch, split_lift_watch, timed_split_hold_watch
from dev_org.loop_wiring.groom_split import split_hold_watch

FIXTURES = Path(__file__).parent / "fixtures" / "flow_replays"
PASS_ENDS = frozenset({"loop.picked", "loop.no_eligible"})
#: The only records the watch and its reliefs read from the loop.
READ_KINDS = PASS_ENDS | {"loop.skipped", "loop.retry_after_review", "backlog.groom_failed"}
#: What epic #3611 allows from the stall's start to its record.
LIMIT = timedelta(minutes=15)
#: The loop looks about once a minute, and the watch acts at the first look after its limit.
LOOK = timedelta(minutes=1)
#: When the watch acts today: up to one look later than the epic allows (issue #4638).
MEASURED = LIMIT + LOOK
#: A personal path, an email address or a token that must never be kept in a fixture.
_PRIVATE = re.compile(
    r"/home/|/Users/|@[a-z0-9-]+\.[a-z]|gh[pousr]_[A-Za-z0-9]{8,}|github_pat_|sk-[A-Za-z0-9]{8,}|Bearer "
)
SLICE = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/dev_org/core/flow/top_blocker.py\n\n## Depends on\n\n- nothing\n"
)


@dataclass(frozen=True)
class Stall:
    """What one stall's trace cannot say: labels from GitHub, and the items a relief must name."""

    blockers: frozenset[str]
    #: The issues that stood still behind the blockers.
    held: frozenset[str]
    unready: frozenset[str]
    split: frozenset[str] = frozenset()


STALLS = {
    "3534": Stall(
        blockers=frozenset({"863"}),
        held=frozenset({"2198", "3181", "3361", "3437"}),
        unready=frozenset({"863"}),
        split=frozenset({"863", "2198", "3181", "3361", "3437"}),
    ),
    "3541": Stall(
        blockers=frozenset({"3345", "3358"}),
        held=frozenset({"3303", "3181"}),
        unready=frozenset({"3303"}),
        split=frozenset({"3303", "3181"}),
    ),
    "3606": Stall(
        blockers=frozenset({"3325"}),
        held=frozenset({"3454", "3471", "3472", "3489", "3490", "3491", "3492"}),
        unready=frozenset({"3325"}),
    ),
}

Record = dict[str, object]


def _at(record: Record) -> datetime:
    return datetime.fromisoformat(str(record["occurred_at"]))


def _payload(record: Record) -> dict[str, object]:
    payload = record["payload"]
    assert isinstance(payload, dict)
    return payload


def _records(stall: str) -> list[Record]:
    """The kept trace records of one stall, in their order."""
    lines = (FIXTURES / f"{stall}.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def _start(records: list[Record]) -> datetime:
    """The stall starts when the first kept pass ends; a failure or send-back before it is its history."""
    first_skip = min(_at(r) for r in records if r["event_type"] == "loop.skipped")
    return min(_at(r) for r in records if r["event_type"] in PASS_ENDS and _at(r) >= first_skip)


def _until_limit(records: list[Record]) -> list[Record]:
    """The records, then the last pass again at each look until the limit has passed.

    Only issue #3606 needs this. Its supervisor marked issue #3325 ready three
    minutes after the seven issues began to wait, and here nobody does.
    """
    ends = [i for i, r in enumerate(records) if r["event_type"] in PASS_ENDS]
    last_pass = records[ends[-2] + 1 :]
    last, start = _at(records[-1]), _start(records)
    looks = max(0, -((last - start - MEASURED) // LOOK))
    shifted = [
        record | {"occurred_at": (_at(record) + LOOK * n).isoformat()}
        for n in range(1, looks + 1)
        for record in last_pass
    ]
    return records + shifted


def _issue(key: str, stall: Stall, reasons: set[str], pr: str | None) -> BoardIssue:
    """One issue as GitHub showed it that hour, with the dependencies its skips name."""
    waits = {n: "open" for reason in reasons for n in re.findall(r"^waits for #(\d+) to merge$", reason)}
    labels = {"type:delivery", "prio:2"}
    labels |= {NEEDS_SPLIT_LABEL} if key in stall.split else set()
    labels |= set() if key in stall.unready else {READY_LABEL}
    body = SLICE.replace("- nothing", "\n".join(f"- #{n}" for n in waits) or "- nothing")
    return BoardIssue(
        key, f"issue {key}", frozenset(labels), has_open_pr=pr is not None, body=body, dependencies=waits
    )


class Board:
    """A board double with the stall's issues, changed only by the reliefs."""

    def __init__(self, stall: Stall, records: list[Record]) -> None:
        reasons: dict[str, set[str]] = {}
        prs: dict[str, str] = {}
        for record in records:
            payload = _payload(record)
            key = str(payload.get("external_id"))
            if record["event_type"] == "loop.skipped":
                reasons.setdefault(key, set()).add(str(payload["reason"]))
            if record["event_type"] == "loop.retry_after_review":
                prs[key] = str(payload["pr"])
        self.issues = {key: _issue(key, stall, said, prs.get(key)) for key, said in reasons.items()}

    def listed(self) -> list[BoardIssue]:
        return list(self.issues.values())

    def ready(self) -> set[str]:
        return {key for key, issue in self.issues.items() if READY_LABEL in issue.labels}

    def add_issue_label(self, external_id: str, label: str) -> None:
        old = self.issues[external_id]
        self.issues[external_id] = replace(old, labels=old.labels | {label})

    def remove_issue_label(self, external_id: str, label: str) -> None:
        old = self.issues[external_id]
        self.issues[external_id] = replace(old, labels=old.labels - {label})

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id, body


@dataclass
class _SentBack:
    """The loop's sent-back step: each released rework is withheld until its pull request is pushed."""

    withheld: dict[str, str] = field(default_factory=dict)


@dataclass
class Replay:
    """One stall's records, read in turn through the idle watch and the loop's reliefs."""

    stall: str
    trace: Path
    events: list[tuple[datetime, str, dict[str, object]]] = field(default_factory=list)

    def __post_init__(self) -> None:
        kept = _records(self.stall)
        self.start, self.records = _start(kept), _until_limit(kept)
        self.now = _at(kept[0])
        self.board, self.sent_back = Board(STALLS[self.stall], kept), _SentBack()
        self.trace.write_text("", encoding="utf-8")
        listed, board = self.board.listed, lambda: self.board
        self.idle = IdleWatch(
            top_blocker=top_blocker,
            no_relief=lambda top: no_relief_reason(top, listed()),
            owner_blocker=owner_blocker,
        )
        self.rework = ReworkRelief(clock=lambda: self.now)
        self.watches = (
            timed_split_hold_watch(self.trace, listed, self.emit, now=lambda: self.now),
            split_hold_watch(self.trace, listed, board, self.emit),
            split_lift_watch(self.trace, listed, board, self.emit),
            ready_blocker_watch(self.trace, listed, board, self.emit),
        )

    def emit(self, kind: str, payload: dict[str, object]) -> None:
        """Record what the watch says, and let the idle watch see it, as the loop does."""
        self.events.append((self.now, kind, payload))
        self._read({"event_type": kind, "occurred_at": self.now.isoformat(), "payload": payload})

    def _read(self, record: Record) -> None:
        with self.trace.open("a", encoding="utf-8") as out:
            out.write(json.dumps(record) + "\n")
        for kind, payload in self.idle.note(str(record["event_type"]), _payload(record)):
            self.emit(kind, payload)

    def run(self) -> Replay:
        for record in self.records:
            self.now = _at(record)
            self._read(record)
            if record["event_type"] == "loop.retry_after_review":
                sent = _payload(record)
                why = f"PR #{sent['pr']}'s review was already sent back; it awaits a push"
                self.sent_back.withheld[str(sent["external_id"])] = why
            if record["event_type"] in PASS_ENDS and self.now >= self.start:
                self._look()
        return self

    def _look(self) -> None:
        """End one pass with a lane free, then run every relief once."""
        seconds = (self.now - self.start).total_seconds()
        for kind, payload in self.idle.pass_ended(seconds, free_lanes=1, ready=self.board.ready()):
            self.emit(kind, payload)
        for watch in self.watches:
            watch.step()
        self.rework(self.board.listed(), self.sent_back, self.emit)

    def within(self, limit: timedelta, kind: str) -> list[dict[str, object]]:
        return [sent for at, seen, sent in self.events if seen == kind and at - self.start <= limit]


def _named(relief: dict[str, object]) -> str:
    """The item one relief acted on: the pull request it released, or the issue it changed."""
    return str(relief.get("pr") or relief.get("item")).removeprefix("#")


@pytest.mark.parametrize("stall", sorted(STALLS))
def test_each_excerpt_is_trimmed_and_holds_nothing_private(stall: str) -> None:
    """Acceptance 1: only the fields the watch reads, in time order, with no path, address or token."""
    records = _records(stall)
    assert _PRIVATE.search((FIXTURES / f"{stall}.jsonl").read_text(encoding="utf-8")) is None
    assert {key for record in records for key in record} == {"event_type", "occurred_at", "payload"}
    assert {record["event_type"] for record in records} <= READ_KINDS
    kept = {key for record in records for key in _payload(record)}
    assert kept <= {"external_id", "reason", "pr", "kind", "error"}
    assert records == sorted(records, key=_at)


@pytest.mark.parametrize("stall", sorted(STALLS))
def test_each_stall_is_named_idle_within_16_minutes(stall: str, tmp_path: Path) -> None:
    """Acceptance 2: one ``flow.idle`` at most 16 minutes after the start, with the stall's own issues."""
    replay = Replay(stall, tmp_path / "trace.jsonl").run()
    [idle] = replay.within(MEASURED, "flow.idle")
    waiting = idle["waiting"]
    assert isinstance(waiting, list)
    assert set(waiting) >= STALLS[stall].held


@pytest.mark.parametrize("stall", ["3534", "3541"])
def test_a_lifted_stall_is_noticed_and_freed_within_16_minutes(stall: str, tmp_path: Path) -> None:
    """Acceptance 2: at most 16 minutes after the start, the spell is recorded and all it held is freed."""
    replay = Replay(stall, tmp_path / "trace.jsonl").run()
    assert len(replay.within(MEASURED, "flow.idle")) == 1
    freed: set[str] = set()
    for relief in replay.within(MEASURED, "flow.relieved"):
        frees = relief["frees"]
        assert isinstance(frees, list)
        freed.update(frees)
    assert freed == STALLS[stall].held


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="missing rule: name an idle spell before 15 minutes have passed (issue #4638)",
)
@pytest.mark.parametrize("stall", sorted(STALLS))
def test_each_stall_is_recorded_no_later_than_the_limit(stall: str, tmp_path: Path) -> None:
    """Acceptance 2 to the letter: the watch waits 15 minutes and then for a look, so it is just late."""
    replay = Replay(stall, tmp_path / "trace.jsonl").run()
    assert len(replay.within(LIMIT, "flow.idle")) == 1


def test_every_wait_of_the_unlifted_stall_ends_at_its_one_blocker() -> None:
    """Acceptance 3: following the recorded waits, as issue #4587 asks, always reaches issue #3325."""
    stall = STALLS["3606"]
    issues = Board(stall, _records("3606")).issues
    roots: set[str] = set()
    for key in stall.held:
        root = key
        for _ in issues:
            root = next(iter(issues[root].dependencies), root)
        roots.add(root)
    assert roots == stall.blockers


@pytest.mark.parametrize(
    "stall",
    [
        "3534",
        "3541",
        pytest.param(
            "3606",
            marks=pytest.mark.xfail(
                strict=True,
                raises=AssertionError,
                reason="missing rule: follow a chain of waits to its root (issue #4587)",
            ),
        ),
    ],
)
def test_each_stall_is_relieved_by_naming_its_blocker(stall: str, tmp_path: Path) -> None:
    """Acceptance 2 and 3: ``flow.relieved`` names each blocker; issue #3606 waits for a missing rule."""
    replay = Replay(stall, tmp_path / "trace.jsonl").run()
    named = {_named(relief) for relief in replay.within(MEASURED, "flow.relieved")}
    assert named >= STALLS[stall].blockers
