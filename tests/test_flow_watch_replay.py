"""Replay the three stalls of epic #3611 through every relief the board loop runs (issue #4062).

A supervisor found these stalls by hand on 21 to 24 December: issue #3534 (a
split proposal that failed again and again), issue #3541 (rework skipped on
sent-back PRs) and issue #3606 (ready issues waiting on an issue never
labelled ready). Their trimmed trace excerpts are kept under
``tests/fixtures/flow_watch_replay/``, each naming its issue on its first line.
Each is replayed minute by minute on a fake clock through the idle watch, the
split hold, the hold lift, the ready relief, the groomer's blocker relief, the
rework relief and the idle lesson together, so a later change to any one rule
that lets a stall come back turns this test red. No lane picks unless a test
asks for it, so a spell is named even when its blocker is relieved early.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

import pytest

from dev_org.commands.groom_apply import standing_applier
from dev_org.core.backlog_groom import GroomNeed, serve_groom_needs
from dev_org.core.board import BoardIssue, slice_reasons
from dev_org.core.flow.idle_relief import ReworkRelief
from dev_org.core.flow.ready_top_blocker import no_relief_reason
from dev_org.core.flow.top_blocker import top_blocker
from dev_org.core.flow.unexplained_idle import GRACE
from dev_org.core.flow.unexplained_idle import UnexplainedIdle as IdleLesson
from dev_org.core.labels import NEEDS_SPLIT_LABEL
from dev_org.core.stall.idle import IdleWatch
from dev_org.loop_wiring.flow_watch import ready_blocker_watch, split_lift_watch
from dev_org.loop_wiring.groom_split import split_hold_watch

if TYPE_CHECKING:
    from collections.abc import Callable

FIXTURES = Path(__file__).parent / "fixtures" / "flow_watch_replay"
#: Each stall's kept excerpt, and the relief rules that lift it (issue #3805). Without the
#: split hold, the ready relief labels issue #863 ready, so stall #3534 loses both.
EXCERPTS: dict[str, tuple[str, frozenset[str]]] = {
    "3534": ("split_proposal_3534.jsonl", frozenset({"split_hold", "ready_blocker"})),
    "3541": ("rework_3541.jsonl", frozenset({"rework"})),
    "3606": ("ready_blocker_3606.jsonl", frozenset({"groom_ready"})),
}
LIMIT = timedelta(minutes=15)
#: A personal path or a token that must never be kept in a fixture.
_PRIVATE = re.compile(r"/home/|/Users/|gh[pousr]_[A-Za-z0-9]{8,}|github_pat_|sk-[A-Za-z0-9]{8,}|Bearer ")
SLICE = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/dev_org/core/flow/top_blocker.py\n\n## Depends on\n\n- nothing\n"
)
SPLIT = frozenset({"ready", "type:delivery", NEEDS_SPLIT_LABEL, "prio:2"})
UNREADY_SPLIT = SPLIT - {"ready"}
SLICED = frozenset({"type:delivery", "prio:2"})
#: What each issue of stall #3606 depended on, as its skip reasons in the trace say.
DEPENDS = {
    "3454": "3325",
    "3471": "3454",
    "3472": "3454",
    "3489": "3472",
    "3490": "3472",
    "3491": "3472",
    "3492": "3472",
}
#: Each stall's board as (issue, labels, open PR), and the blocking items its reliefs must name.
STALLS: dict[str, tuple[list[tuple[str, frozenset[str], bool]], list[str]]] = {
    "3534": (
        [("863", UNREADY_SPLIT, False)] + [(key, SPLIT, False) for key in ("2198", "3181", "3361", "3437")],
        ["863"],
    ),
    "3541": ([("3303", UNREADY_SPLIT, True), ("3181", SPLIT, True)], ["3345", "3358"]),
    "3606": (
        [("3325", SLICED, False)] + [(key, SLICED | {"ready"}, False) for key in DEPENDS],
        ["3325"],
    ),
}


def records(issue: str) -> list[dict[str, object]]:
    """The kept trace excerpt of one stall, in its order, without its header line."""
    lines = _excerpt(issue).splitlines()
    return [json.loads(line) for line in lines if line.strip() and not line.startswith("#")]


def _excerpt(issue: str) -> str:
    return (FIXTURES / EXCERPTS[issue][0]).read_text(encoding="utf-8")


def _at(record: dict[str, object]) -> datetime:
    return datetime.fromisoformat(str(record["occurred_at"]))


class Board:
    """A board double holding one stall's issues, changed only by the reliefs."""

    def __init__(self, issue: str) -> None:
        self.issues = {
            key: BoardIssue(
                external_id=key,
                title=f"issue {key}",
                labels=labels,
                body=SLICE,
                has_open_pr=pr,
                dependencies={DEPENDS[key]: "open"} if key in DEPENDS else {},
            )
            for key, labels, pr in STALLS[issue][0]
        }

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


class LessonBoard:
    """A board that only remembers the lesson issues filed and the comments written on them."""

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


class _Watch(Protocol):
    """One relief the loop steps once a pass."""

    def step(self) -> object: ...


@dataclass
class _Retry:
    """The loop's sent-back step: each released rework withheld until its pull request is pushed."""

    withheld: dict[str, str] = field(default_factory=dict)


@dataclass
class GroomReady:
    """The idle groomer's blocker relief alone; what its split proposals did is on the trace."""

    board: Board
    emit: Callable[[str, dict[str, object]], None]

    def step(self) -> object:
        def propose(need: GroomNeed) -> bool:
            raise AssertionError(need)  # no replayed relief may need the engine

        propose.apply = standing_applier(lambda: self.board)  # type: ignore[attr-defined, arg-type, return-value]
        issues = self.board.listed()
        on_trace = frozenset(i.external_id for i in issues if NEEDS_SPLIT_LABEL in i.labels)
        return serve_groom_needs(issues, propose, self.emit, served=on_trace)


@dataclass
class Replay:
    """One stall on a fake clock, through the idle watch, every relief the loop runs, and the lesson."""

    issue: str
    trace: Path
    #: The relief rules taken out of this replay, if any (issue #3805).
    without: frozenset[str] = frozenset()
    #: Whether a free lane picks an issue a relief made ready, as the loop would.
    lane_picks: bool = False
    events: list[tuple[datetime, str, dict[str, object]]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.records = records(self.issue)
        # The spell opens when the first empty pass ends; earlier send-backs and failed splits are kept too.
        self.start = min(_at(r) for r in self.records if r["event_type"] == "loop.no_eligible")
        self.now, self.fed = self.start, 0
        self.skips: dict[str, dict[str, object]] = {}
        self.picked: set[str] = set()
        self.board, self.lessons, self.retry = Board(self.issue), LessonBoard(), _Retry()
        self.lesson = IdleLesson(board=self.lessons)
        self.trace.write_text("", encoding="utf-8")
        self.idle = IdleWatch(
            top_blocker=top_blocker, no_relief=lambda top: no_relief_reason(top, self.board.listed())
        )
        self.rework = ReworkRelief(clock=lambda: self.now)
        listed, board = self.board.listed, lambda: self.board
        watches: dict[str, _Watch] = {
            "split_hold": split_hold_watch(self.trace, listed, board, self.emit),
            "split_lift": split_lift_watch(self.trace, listed, board, self.emit),
            "ready_blocker": ready_blocker_watch(self.trace, listed, board, self.emit),
            "groom_ready": GroomReady(self.board, self.emit),
        }
        self.watches = tuple(watch for name, watch in watches.items() if name not in self.without)

    def emit(self, kind: str, payload: dict[str, object]) -> None:
        """Record one event on the trace, and pass it to the idle watch and the lesson, as the loop does."""
        self.events.append((self.now, kind, payload))
        self._append({"event_type": kind, "occurred_at": self.now.isoformat(), "payload": payload})
        self.lesson.on_event(kind, payload, self.now)
        for follow, more in self.idle.note(kind, payload):
            self.emit(follow, more)

    def _append(self, record: dict[str, object]) -> None:
        with self.trace.open("a", encoding="utf-8") as out:
            out.write(json.dumps(record) + "\n")

    def _feed(self, record: dict[str, object]) -> None:
        """Hand one kept record on as the loop wrote it, remembering each skip and send-back."""
        payload = dict(record["payload"])  # type: ignore[call-overload]
        kind = str(record["event_type"])
        if kind == "loop.skipped":
            self.skips[str(payload["external_id"])] = payload
        if kind == "loop.retry_after_review":
            why = f"PR #{payload['pr']}'s review was already sent back; it awaits a push"
            self.retry.withheld[str(payload["external_id"])] = why
        self._append(record)
        for follow, more in self.idle.note(kind, payload):
            self.emit(follow, more)

    def _ready(self) -> set[str]:
        return {key for key in self.skips if "ready" in self.board.issues[key].labels}

    def _pick(self) -> None:
        """Let a free lane take each issue that may start now, once."""
        board = self.board.listed()
        for issue in board:
            if issue.external_id not in self.picked and not slice_reasons(issue, board):
                self.picked.add(issue.external_id)
                self.idle.note("loop.picked", {"external_id": issue.external_id})

    def minute(self, minute: int) -> None:
        """One pick pass and one round of every relief, ``minute`` minutes into the spell."""
        self.now = self.start + timedelta(minutes=minute)
        due = [r for r in self.records[self.fed :] if _at(r) <= self.now]
        for record in due:
            self._feed(record)
        self.fed += len(due)
        for payload in self.skips.values():  # each pass skips the same issues again
            self.idle.note("loop.skipped", payload)
        if self.lane_picks:
            self._pick()
        for kind, payload in self.idle.pass_ended(minute * 60.0, free_lanes=2, ready=self._ready()):
            self.emit(kind, payload)
        for watch in self.watches:
            watch.step()
        if "rework" not in self.without:
            self.rework(self.board.listed(), self.retry, self.emit)

    def run(self) -> Replay:
        """Replay the whole limit, then let the loop run on past the lesson's grace."""
        for minute in range(int(LIMIT.total_seconds() // 60) + 1):
            self.minute(minute)
        self.lesson.on_event("", {}, self.now + GRACE)
        return self

    def relieved(self) -> list[tuple[datetime, dict[str, object]]]:
        return [(at, payload) for at, kind, payload in self.events if kind == "flow.relieved"]


def _names(payload: dict[str, object]) -> set[str]:
    """The blocking items one relief names, bare of their ``#``."""
    named = {str(payload.get("item", "")).lstrip("#"), str(payload.get("pr", ""))}
    return named - {""}


@pytest.mark.parametrize("issue", sorted(STALLS))
def test_each_kept_excerpt_is_private_free(issue: str) -> None:
    """Acceptance 1: each excerpt holds no token or personal path and stays within the limit."""
    text = _excerpt(issue)
    assert _PRIVATE.search(text) is None
    kept = records(issue)
    assert all(set(r) == {"event_type", "occurred_at", "payload"} for r in kept)
    skips = [_at(r) for r in kept if r["event_type"] == "loop.skipped"]
    assert max(skips) - min(skips) <= LIMIT


@pytest.mark.parametrize("issue", sorted(STALLS))
def test_each_replayed_stall_is_relieved_within_15_minutes(issue: str, tmp_path: Path) -> None:
    """Acceptance 2: one ``flow.relieved`` names each blocking item within 15 minutes of the spell."""
    replay = Replay(issue, tmp_path / "trace.jsonl").run()
    reliefs = replay.relieved()
    assert reliefs
    for item in STALLS[issue][1]:
        naming = [at for at, payload in reliefs if item in _names(payload)]
        assert len(naming) == 1, (item, reliefs)
        assert naming[0] - replay.start <= LIMIT


@pytest.mark.parametrize("issue", sorted(STALLS))
def test_a_replayed_stall_files_no_lesson_once_relieved(issue: str, tmp_path: Path) -> None:
    """Acceptance 3: a rule explains each stall, so the lesson files and comments on nothing."""
    replay = Replay(issue, tmp_path / "trace.jsonl", lane_picks=True).run()
    assert replay.relieved()
    assert replay.lessons.filed == []
    assert replay.lessons.commented == []


@pytest.mark.parametrize("issue", sorted(EXCERPTS))
def test_each_excerpt_names_its_issue_at_the_top(issue: str) -> None:
    """Issue #3805, criterion 2: each excerpt's first line names the issue it was cut for."""
    first = _excerpt(issue).splitlines()[0]
    assert first.startswith(f"# From issue #{issue}:")
    assert records(issue)


def _idle_spells(replay: Replay) -> list[datetime]:
    return [at for at, kind, _ in replay.events if kind == "flow.idle"]


@pytest.mark.parametrize("issue", sorted(EXCERPTS))
def test_each_excerpt_records_a_spell_and_one_relief_per_blocker(issue: str, tmp_path: Path) -> None:
    """Issue #3805, criterion 1: one spell, each blocker relieved once within 15 minutes of its opening."""
    replay = Replay(issue, tmp_path / "trace.jsonl").run()
    opened = _spell_openings(replay)
    assert len(opened) == 1, opened
    for item in STALLS[issue][1]:
        naming = [at for at, payload in replay.relieved() if item in _names(payload)]
        assert len(naming) == 1, (item, replay.relieved())
        assert timedelta(0) <= naming[0] - min(opened) <= LIMIT


def _spell_openings(replay: Replay) -> set[datetime]:
    """When each recorded spell opened: its record's time less the idle time it reports.

    The idle watch and the rework relief may each record the same spell, so equal openings count once.
    """
    return {
        at - timedelta(seconds=float(str(payload["idle_s"])))
        for at, kind, payload in replay.events
        if kind == "flow.idle"
    }


@pytest.mark.parametrize("issue", sorted(EXCERPTS))
def test_without_its_relief_rule_the_spell_stays_unrelieved(issue: str, tmp_path: Path) -> None:
    """Issue #3805, criterion 3: with the rule taken out, the spell is recorded and nothing relieves it."""
    replay = Replay(issue, tmp_path / "trace.jsonl", without=EXCERPTS[issue][1]).run()
    assert _idle_spells(replay)
    assert replay.relieved() == []
