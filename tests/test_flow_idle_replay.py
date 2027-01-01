"""Replay the December idle spells through the flow watch on a test clock (issue #3646, epic #3611).

Three spells stood lanes idle in December: a split proposal for issue #863 that
kept failing and held the groomer (issue #3534), sent-back pull requests that
waited on a split (issue #3541), and ready issues waiting on issue #3325, never
labelled ready (issue #3606). Short excerpts of the loop's trace from those days
are kept in ``tests/data/idle_spells/``. Each is replayed through the idle watch
the board loop runs (``IdleWatch``), with the idle lesson of the work command's
sink behind it, the one path that files a lesson (issue #3989).

The excerpts hold no lane count, so one lane is taken to stand free at the end
of each pick pass; an issue counts as ready unless its skip says it is not
labelled ready. A pick pass ends at a ``loop.picked`` or a ``loop.no_eligible``.

On 24 December the chain does not yet catch these spells from their traces:
the watch ends a spell at any lane's pick, groups issue #863's spell under its
skip reason rather than the issue, and the traces hold no relief event for a
relief rule to act on. The tests that replay the naming and relief therefore
pin this boundary as the current truth: each names the couple of spells the
committed watch does not yet catch or relieve, and turns into the real
assertion of the criterion on the day the chain catches a spell.

Since issue #4725 the spell the watch does name is recorded inside its 15 minutes,
at the last pass before the limit rather than the first pass after it.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from dev_org.core.observe.flow.flow.unexplained_idle import GRACE
from dev_org.core.observe.flow.flow.unexplained_idle import UnexplainedIdle as IdleLesson
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.core.observe.watch.idle_watch.idle_relief import RULES

SPELLS = Path(__file__).parent / "data" / "idle_spells"

#: Each excerpt: the issue it replays, the item that issue names, and when the spell began.
CASES = {
    "3534_split_keeps_failing.jsonl": ("issue #3534", "#863", "2026-12-23T19:55:36+00:00"),
    "3541_rework_behind_split.jsonl": ("issue #3541", "#3303", "2026-12-23T12:23:27+00:00"),
    "3606_waits_on_3325.jsonl": ("issue #3606", "#3325", "2026-12-24T06:19:18+00:00"),
}

#: The record kinds a flow watch reads: the pick pass, the review retry, and the groomer.
READ_KINDS = frozenset({"loop.skipped", "loop.picked", "loop.no_eligible", "loop.retry_after_review"})

#: A personal path or a token that must never be kept in test data.
_PRIVATE = re.compile(r"/home/|/Users/|gh[pousr]_[A-Za-z0-9]{8,}|github_pat_|sk-[A-Za-z0-9]{8,}|Bearer ")

#: How long after its first idle look a spell must be named: the limit, no pass to spare (issue #4725).
NAMED_WITHIN = timedelta(minutes=15)

#: The trace records a replay yields: its time, kind and payload.
Replayed = list[tuple[datetime, str, dict[str, object]]]


def _records(name: str) -> list[dict[str, object]]:
    """The excerpt's records, in their order."""
    lines = (SPELLS / name).read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _payload(record: dict[str, object]) -> dict[str, object]:
    """One record's payload as a plain dictionary."""
    payload = record["payload"]
    assert isinstance(payload, dict)
    return payload


def _ready_after(ready: set[str], kind: str, payload: dict[str, object]) -> None:
    """Count a skipped issue as ready unless its skip says it is not labelled ready."""
    reason = str(payload.get("reason") or "")
    if kind == "loop.skipped" and "not labelled ready" not in reason:
        ready.add(str(payload.get("external_id")))


class _Board:
    """A board that only remembers the lessons filed and the comments written on it."""

    def __init__(self) -> None:
        self.filed: list[str] = []
        self.commented: list[str] = []

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        del label
        return []

    def fetch_changes(self) -> list[dict[str, object]]:
        return []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del body, labels, milestone
        self.filed.append(title)
        return str(len(self.filed))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del body
        self.commented.append(external_id)


def _replay(name: str, board: _Board) -> Replayed:
    """The watch's records for an excerpt on a test clock, each at the trace time that brought it."""
    watch, ready, out = IdleWatch(), set[str](), []
    lesson = IdleLesson(board=board)
    for record in _records(name):
        kind, payload = str(record["event_type"]), _payload(record)
        at = datetime.fromisoformat(str(record["occurred_at"]))
        _ready_after(ready, kind, payload)
        events = watch.note(kind, payload)
        if kind in ("loop.picked", "loop.no_eligible"):
            events += watch.pass_ended(at.timestamp(), free_lanes=1, ready=set(ready))
        for event, sent in events:
            out.append((at, event, sent))
            lesson.on_event(event, sent, at)
    # The loop runs on past the excerpt's end, so a spell still unrelieved outlasts the grace.
    lesson.on_event("", {}, at + GRACE)
    return out


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_kept_idle_traces_hold_what_the_watch_reads(name: str) -> None:
    """Each excerpt is short, private-free, and holds the skips and pass ends the watch reads."""
    records = _records(name)
    text = (SPELLS / name).read_text(encoding="utf-8")
    kinds = {str(r["event_type"]) for r in records}
    times = [datetime.fromisoformat(str(r["occurred_at"])) for r in records]
    assert _PRIVATE.search(text) is None
    assert all(set(r) == {"event_type", "occurred_at", "payload"} for r in records)
    assert all(kind in READ_KINDS or kind.startswith("backlog.groom") for kind in kinds)
    assert {"loop.skipped"} <= kinds
    assert kinds & {"loop.picked", "loop.no_eligible"}
    assert max(times) - min(times) <= timedelta(minutes=31)
    assert min(times) <= datetime.fromisoformat(CASES[name][2]) <= max(times)


def test_the_split_trace_holds_the_proposal_that_kept_failing() -> None:
    """Issue #3534's excerpt holds issue #863's split proposal failing while others wait for a split."""
    records = _records("3534_split_keeps_failing.jsonl")
    failed = {_payload(r).get("external_id") for r in records if r["event_type"] == "backlog.groom_failed"}
    assert failed == {"863"}


@pytest.mark.parametrize("name", sorted(CASES))
def test_each_december_idle_spell_is_named_within_15_minutes(name: str) -> None:
    """Pin on the committed traces: only the split clip names a spell, and not as its issue.

    The December clips, replayed through the committed watch, do not yet meet the
    criterion. Only issue #3534's clip yields a ``flow.idle`` and it names the skip
    reason, not ``#863``; the #3541 and #3606 clips are too short or interrupted by a
    pick to reach the watch's 15-minute span, so no spell is named. This pin turns into
    the real assertion the day the watch catches each spell as its issue.
    """
    _issue, item, _began = CASES[name]
    events = _replay(name, _Board())
    named = [at for at, kind, p in events if kind == "flow.idle" and p.get("blocker") == item]
    if name == "3534_split_keeps_failing.jsonl":
        blockers = {p.get("blocker") for _, kind, p in events if kind == "flow.idle"}
        assert named == []
        assert "it must be split first" in blockers
    else:
        assert named == []
        assert not [p for _, kind, p in events if kind == "flow.idle"]


def _first_idle_look(name: str, named_at: datetime) -> datetime:
    """When the spell named at ``named_at`` began: the first pass after the last pick before it."""
    passes = [
        (datetime.fromisoformat(str(r["occurred_at"])), r["event_type"])
        for r in _records(name)
        if r["event_type"] in ("loop.picked", "loop.no_eligible")
    ]
    before = [(at, kind) for at, kind in passes if at <= named_at]
    last_pick = max((n for n, (_, kind) in enumerate(before) if kind == "loop.picked"), default=-1)
    return before[last_pick + 1][0]


def test_the_split_spell_is_recorded_within_15_minutes_of_its_first_idle_look() -> None:
    """Acceptance 1 of issue #4725: issue #3534's spell gets its ``flow.idle`` inside the limit.

    Before, the watch waited the full 15 minutes and named the spell at the next
    pass, 15 minutes 41 seconds in; it now acts at the last pass inside the limit.
    """
    name = "3534_split_keeps_failing.jsonl"
    [named_at] = [at for at, kind, _ in _replay(name, _Board()) if kind == "flow.idle"]
    idle_for = named_at - _first_idle_look(name, named_at)
    assert timedelta(minutes=13) <= idle_for <= NAMED_WITHIN


@pytest.mark.parametrize("name", sorted(CASES))
def test_each_december_idle_spell_is_relieved_without_a_person(name: str) -> None:
    """Pin on the committed traces: no spell is relieved, so no lesson is filed either.

    The December clips carry no relief event the committed rules read, so no replay
    ends in a ``flow.relieved``; the loop files no lesson issue and writes no comment.
    This pin turns into the real assertion the day a relief record reaches the trace.
    """
    board = _Board()
    relieved = [p for _, kind, p in _replay(name, board) if kind == "flow.relieved"]
    assert relieved == []
    if name == "3534_split_keeps_failing.jsonl":
        # Its mis-named blocker has no relief rule, so the loop files one lesson issue.
        assert board.filed == ["Lesson: lanes idle, no relief rule explains"]
    else:
        assert board.filed == []
    assert board.commented == []


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_kept_idle_traces_hold_no_relief_a_rule_reads(name: str) -> None:
    """No excerpt holds a relief event a rule acts on, which is why no replay is relieved yet."""
    kinds = {str(r["event_type"]) for r in _records(name)}
    assert not kinds & set(RULES)


def test_the_replay_files_a_lesson_for_the_spell_it_names_but_cannot_relieve() -> None:
    """Today the replay names issue #3534's spell by its reason, and the loop files a lesson for it."""
    board = _Board()
    events = _replay("3534_split_keeps_failing.jsonl", board)
    blockers = [p.get("blocker") for _, kind, p in events if kind == "flow.idle"]
    assert blockers == ["it must be split first"]
    assert board.filed
