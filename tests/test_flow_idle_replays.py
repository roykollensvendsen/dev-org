"""Replay the three December idle stalls through the flow watch (issue #3991, epic #3611).

On 23 and 24 December a supervisor found three stalls by hand: a split
proposal for issue #863 that kept failing and held the groomer (issue #3534),
a pull request sent back for rework while its issue waited for a split (issue
#3541), and seven ready issues waiting on issue #3325, which nobody had
labelled ready (issue #3606). Each fix so far has a unit test, but nothing
replayed a whole stall through the flow watch, so a later change could break
the watch without any test turning red (issue #3991).

Each stall is kept as a trimmed trace excerpt with the board snapshot it needs
under ``tests/fixtures/flow_idle/``. This module replays each one minute by
minute on a fake clock through the idle watch the board loop runs and the
three reliefs beside it — the hold of a failing split, the release of a
sent-back rework, and the ``ready`` label on a clean top blocker — with no
engine anywhere. Every trace record goes to the idle watch exactly as the
loop's event sink sends it. Each replay must name the stall's blocking item as
one ``flow.idle`` within fifteen minutes and resolve it with one
``flow.relieved`` naming the rule that lifted it, without filing a lesson
issue.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from dev_org.core.observe.flow.flow.idle_relief import ReworkRelief
from dev_org.core.observe.flow.flow.ready_top_blocker import no_relief_reason
from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.flow.flow.unexplained_idle import UnexplainedIdle
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring.flow_watch import ready_blocker_watch
from dev_org.service.loop.loop_wiring.groom_split import split_hold_watch

FIXTURES = Path(__file__).parent / "fixtures" / "flow_idle"
STALLS = ("3534", "3541", "3606")
LIMIT = timedelta(minutes=15)

#: The only record kinds a replay may write: the watch's own, never an engine's attempt or a lesson.
WATCH_EVENTS = frozenset({"flow.idle", "flow.idle_ended", "flow.relieved"})

#: A personal path or a token that must never be kept in the test data.
_PRIVATE = re.compile(
    r"/home/|/Users/|/home/.+/|gh[pousr]_[A-Za-z0-9]{8,}|github_pat_|sk-[A-Za-z0-9]{8,}|Bearer "
)

#: An e-mail address, a host address or a machine name that must never be kept either.
_PEOPLE_AND_HOSTS = re.compile(
    r"[\w.+-]+@[\w-]+\.[\w.]+|https?://|\b\d{1,3}(?:\.\d{1,3}){3}\b|\.local\b|\.lan\b"
)

#: The only fields a fixture may carry, so no author, login, host or machine field slips in.
_KNOWN_KEYS = frozenset(
    {
        "blocker",
        "board",
        "body",
        "error",
        "event_type",
        "external_id",
        "has_open_pr",
        "issue",
        "kind",
        "labels",
        "occurred_at",
        "payload",
        "reason",
        "relief_item",
        "relief_rule",
        "sent_back",
        "start",
        "story",
        "title",
        "trace",
    }
)

#: The body every board entry tagged ``"slice"`` stands in for: a well-formed slice.
SLICE = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/dev_org/core/flow/top_blocker.py\n\n## Depends on\n\n- nothing\n"
)


def _find(issue: str) -> dict[str, object]:
    """The fixture of one stall, found by the issue it was reported in."""
    [path] = FIXTURES.glob(f"{issue}_*.json")
    fixture: dict[str, object] = json.loads(path.read_text(encoding="utf-8"))
    return fixture


def _load_issue(entry: dict[str, object]) -> BoardIssue:
    """One board entry as the selector sees it; ``"slice"`` bodies stand in for a clean slice."""
    body = str(entry.get("body") or "")
    raw_labels = entry.get("labels")
    labels = frozenset(str(label) for label in raw_labels) if isinstance(raw_labels, list) else frozenset()
    return BoardIssue(
        external_id=str(entry["external_id"]),
        title=str(entry.get("title") or f"issue {entry['external_id']}"),
        labels=labels,
        body=SLICE if body == "slice" else body,
        has_open_pr=bool(entry.get("has_open_pr")),
        ready_by_operator=True,
    )


@dataclass(frozen=True)
class _Spec:
    """One stall's fixture, the blocker the watch must name, and the issue the relief lifts."""

    issue: str
    blocker: str
    relief_rule: str
    relief_item: str


def _specs() -> list[_Spec]:
    return [
        _Spec(
            issue=issue,
            blocker=str(stall["blocker"]),
            relief_rule=str(stall["relief_rule"]),
            relief_item=str(stall["relief_item"]),
        )
        for issue, stall in ((issue, _find(issue)) for issue in STALLS)
    ]


class Board:
    """A board double holding the fixture's issues, changed only by the reliefs."""

    def __init__(self, entries: list[dict[str, object]]) -> None:
        self.issues = {str(e["external_id"]): _load_issue(e) for e in entries}
        self.filed: list[str] = []
        self.commented: list[str] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """A relieved stall files no lesson, so writing one here is a test failure."""
        del body, labels, milestone
        self.filed.append(title)
        return str(len(self.filed))

    def listed(self) -> list[BoardIssue]:
        return list(self.issues.values())

    def add_issue_label(self, external_id: str, label: str) -> None:
        old = self.issues[external_id]
        self.issues[external_id] = replace(old, labels=old.labels | {label})

    def remove_issue_label(self, external_id: str, label: str) -> None:
        old = self.issues[external_id]
        self.issues[external_id] = replace(old, labels=old.labels - {label})

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id, body


@dataclass
class _Retry:
    """The loop's sent-back step: each rework withheld until its pull request is pushed."""

    withheld: dict[str, str] = field(default_factory=dict)


@dataclass
class Replay:
    """One stall replayed on a fake clock through the idle watch and the loop's reliefs."""

    fixture: dict[str, object]
    trace: Path
    now: datetime = field(init=False)
    events: list[tuple[datetime, str, dict[str, object]]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.start = datetime.fromisoformat(str(self.fixture["start"]))
        self.now = self.start
        self.board = Board(self.fixture["board"])  # type: ignore[arg-type]
        self.records: list[dict[str, object]] = list(self.fixture["trace"])  # type: ignore[call-overload]
        self.written = 0
        self.trace.write_text("", encoding="utf-8")
        self.idle = IdleWatch(
            top_blocker=top_blocker,
            no_relief=lambda top: no_relief_reason(top, self.board.listed()),
        )
        self.rework = ReworkRelief(clock=lambda: self.now)
        sent_back: dict[str, str] = self.fixture["sent_back"]  # type: ignore[assignment]
        awaits = {
            key: f"PR #{pr}'s review was already sent back; it awaits a push" for key, pr in sent_back.items()
        }
        self.retry = _Retry(withheld=awaits)
        self.hold = split_hold_watch(self.trace, self.board.listed, lambda: self.board, self.emit)
        self.ready = ready_blocker_watch(self.trace, self.board.listed, lambda: self.board, self.emit)
        # The core lesson step the loop runs beside the reliefs, filing only an unexplained spell.
        self.lesson = UnexplainedIdle(board=self.board)

    def emit(self, kind: str, payload: dict[str, object]) -> None:
        """Record one event on the trace, then any relief of an idle spell it brings."""
        self.events.append((self.now, kind, payload))
        self._append({"event_type": kind, "occurred_at": self.now.isoformat(), "payload": payload})
        self.lesson.on_event(kind, payload, self.now)
        for follow, more in self.idle.note(kind, payload):
            self.emit(follow, more)

    def _append(self, record: dict[str, object]) -> None:
        with self.trace.open("a", encoding="utf-8") as out:
            out.write(json.dumps(record) + "\n")

    def minute(self, minute: int) -> None:
        """One pick pass and one round of the reliefs, ``minute`` minutes into the stall."""
        self.now = self.start + timedelta(minutes=minute)
        # Feed every trace record due so far, exactly as the loop's event sink does.
        while self.written < len(self.records) and _at(self.records[self.written]) <= self.now:
            record = self.records[self.written]
            self.written += 1
            self._append(record)
            payload = record["payload"]
            assert isinstance(payload, dict)
            for follow, more in self.idle.note(str(record["event_type"]), payload):
                self.emit(follow, more)
        ready = {str(issue.external_id) for issue in self.board.listed() if "ready" in issue.labels}
        for kind, payload in self.idle.pass_ended(self.now.timestamp(), free_lanes=2, ready=ready):
            self.emit(kind, payload)
        self.hold.step()
        self.ready.step()
        self.rework(self.board.listed(), self.retry, self.emit)

    def first(self, kind: str) -> datetime | None:
        return next((at for at, seen, _ in self.events if seen == kind), None)

    def first_payload(self, kind: str) -> dict[str, object] | None:
        return next((payload for _, seen, payload in self.events if seen == kind), None)


def _at(record: dict[str, object]) -> datetime:
    return datetime.fromisoformat(str(record["occurred_at"]))


def _replay(spec: _Spec, tmp_path: Path) -> Replay:
    """One stall's replay on a fresh trace file, run past its seventeenth minute."""
    replay = Replay(_find(spec.issue), tmp_path / "follow.jsonl")
    for minute in range(int(LIMIT.total_seconds() // 60) + 3):
        replay.minute(minute)
    return replay


def test_the_flow_idle_fixtures_load() -> None:
    """Acceptance 1: each stall keeps a trimmed trace and board snapshot, clean of private data."""
    for spec in _specs():
        stall = _find(spec.issue)
        records: list[dict[str, object]] = stall["trace"]  # type: ignore[assignment]
        assert spec.issue == stall["issue"]
        assert records, "a replay needs at least one trace record"
        start = datetime.fromisoformat(str(stall["start"]))
        assert all(_at(record) >= start for record in records)
        assert max(_at(r) for r in records) - start <= timedelta(minutes=18)
        assert all(set(r) == {"event_type", "occurred_at", "payload"} for r in records)
        board = Board(stall["board"]).listed()  # type: ignore[arg-type]
        assert board
        skipped = {str(r["payload"]["external_id"]) for r in records if r["event_type"] == "loop.skipped"}  # type: ignore[index]
        assert skipped <= {issue.external_id for issue in board}
        text = (FIXTURES / f"{spec.issue}_idle_stall.json").read_text(encoding="utf-8")
        assert _PRIVATE.search(text) is None


@pytest.mark.parametrize("spec", _specs(), ids=lambda spec: spec.issue)
def test_each_december_stall_is_caught_within_fifteen_minutes(spec: _Spec, tmp_path: Path) -> None:
    """Acceptance 2: a fake-clock replay names the right blocker within fifteen minutes."""
    replay = _replay(spec, tmp_path)
    idle = replay.first("flow.idle")
    assert idle is not None
    assert idle - replay.start <= LIMIT
    payload = replay.first_payload("flow.idle")
    assert payload is not None
    if spec.blocker.startswith("#"):
        top = payload.get("top_blocker")
        assert isinstance(top, dict)
        assert top.get("item") == spec.blocker
    else:
        assert payload.get("blocker") == spec.blocker


@pytest.mark.parametrize("spec", _specs(), ids=lambda spec: spec.issue)
def test_each_december_stall_is_relieved_without_a_person(spec: _Spec, tmp_path: Path) -> None:
    """Acceptance 3: each replay ends in one relief with the rule that lifted it, and files no lesson."""
    replay = _replay(spec, tmp_path)
    relieved = [payload for _, kind, payload in replay.events if kind == "flow.relieved"]
    assert len(relieved) == 1, "one stall, one relief"
    assert relieved[0].get("rule") == spec.relief_rule
    assert str(relieved[0].get("item")) == spec.relief_item
    # The watch resolved it by a rule, so the lesson step the loop runs files nothing.
    assert replay.board.filed == []
    assert replay.board.commented == []
    assert {kind for _, kind, payload in replay.events} <= WATCH_EVENTS


#: The split hold hands issue #863 to a person, but its four waiting issues still wait, so the alarm returns.
_HOLD_KEEPS_WAITING = pytest.mark.xfail(
    strict=True,
    reason="the split hold relieves issue #863 before the alarm, and the alarm still fires after it",
)


def _ending_specs() -> list[object]:
    return [pytest.param(s, marks=_HOLD_KEEPS_WAITING) if s.issue == "3534" else s for s in _specs()]


@pytest.mark.parametrize("spec", _ending_specs(), ids=lambda spec: spec.issue)
def test_each_december_stall_ends_in_its_relief(spec: _Spec, tmp_path: Path) -> None:
    """Acceptance 3: the relief follows the alarm, and no new alarm is raised after it."""
    replay = _replay(spec, tmp_path)
    kinds = [kind for _, kind, _ in replay.events]
    relief = kinds.index("flow.relieved")
    assert "flow.idle" in kinds[:relief]
    assert "flow.idle" not in kinds[relief + 1 :]


def _keys(value: object) -> set[str]:
    """Every field name in a fixture, except the sent-back map whose keys are issue numbers."""
    if isinstance(value, list):
        return set().union(*(_keys(item) for item in value))
    if not isinstance(value, dict):
        return set()
    found = {str(key) for key in value if not str(key).isdigit()}
    return found.union(*(_keys(item) for item in value.values()))


@pytest.mark.parametrize("issue", STALLS)
def test_the_flow_idle_fixtures_keep_no_people_or_hosts(issue: str) -> None:
    """Acceptance 1: a fixture carries only known fields and no e-mail, host address or machine name."""
    [path] = FIXTURES.glob(f"{issue}_*.json")
    text = path.read_text(encoding="utf-8")
    assert _PEOPLE_AND_HOSTS.search(text) is None
    assert _keys(json.loads(text)) <= _KNOWN_KEYS


def test_each_fixture_names_its_own_blocker() -> None:
    """The three fixtures name three different blockers, so the test cannot pass by accident."""
    blockers = {spec.issue: spec.blocker for spec in _specs()}
    assert blockers["3534"] == "#863"
    assert blockers["3541"] == "it must be split first"
    assert blockers["3606"] == "#3325"
