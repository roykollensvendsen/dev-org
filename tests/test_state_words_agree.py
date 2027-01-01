"""Status, the tmux delivery window and the voice say a state with the same word.

BOX-R5 says every surface tells the same story in the same words, and
VOICE-R12 says the voice speaks a state with the word every surface shows.
These tests move one fixture delivery, issue 13 of the example shop, through
each state. At each state they read the word ``dev-org status`` draws, the
word the delivery's tmux window draws, and the word ``devorg_delivery``
returns and speaks, and show that all of them are the same (issue #6545).
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import pytest

from dev_org.core.observe.log.log import LogRecord
from dev_org.core.observe.views.views.delivery_window import DeliveryInput, render_delivery_window
from dev_org.entries.cli import cli_view
from dev_org.entries.commands.status.gather import _place, _View
from dev_org.entries.commands.status.render import entry_lines
from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.say import build_say
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.model.board.board import BoardIssue

ROOT = Path(__file__).resolve().parents[1]
SHOP = ROOT / "example" / "shop"
NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)
ISSUE = 13
TITLE = "Prices show two decimals everywhere"

#: Every state word of the vocabulary, longest first so "needs you" is read whole.
STATES = sorted((entry.state for entry in cli_view.MARKS), key=len, reverse=True)

# --------------------------------------------------------------------------
# Reading a state word off a drawn line
# --------------------------------------------------------------------------


def word_after(text: str, lead: str) -> str | None:
    """The state word that follows ``lead`` in ``text``, or None when none follows it."""
    _, found, rest = text.partition(lead)
    return word_at_start(rest) if found else None


def word_at_start(text: str) -> str | None:
    """The state word a line opens with, or None when it opens with none."""
    body = text.strip()
    ends = (" ", ":", ",", ".")
    return next(
        (word for word in STATES if body == word or body.startswith(tuple(word + end for end in ends))), None
    )


def spoken_word(say: str, phrase_end: str) -> str | None:
    """The state word the first spoken sentence gives after the issue is named."""
    return word_after(say, f"{phrase_end}, is ") or word_after(say, f"{phrase_end}, ")


# --------------------------------------------------------------------------
# The fixture delivery, one step for each state
# --------------------------------------------------------------------------


@dataclass
class _StatusFacts:
    """What ``dev-org status`` reads of the delivery: its newest attempt, labels and events."""

    attempt: Literal["running", "waiting", "completed", "failed"] | None = None
    ended_at: datetime | None = None
    labels: frozenset[str] = frozenset({"ready"})
    has_open_pr: bool = False
    events: tuple[str, ...] = ()


@dataclass
class Step:
    """The delivery at one state: what each surface's own records hold at that moment."""

    state: str
    log: list[LogRecord]
    status: _StatusFacts
    voice: dict[str, Any] = field(default_factory=dict)


def _at(minutes_before: float) -> datetime:
    """A moment that many minutes before the story's now."""
    return NOW - timedelta(minutes=minutes_before)


def _rec(
    event_type: str,
    minutes_before: float,
    payload: dict[str, object] | None = None,
    attempt: int | None = None,
) -> LogRecord:
    """One log record of issue 13, read the tolerant way a view reads the log."""
    when = _at(minutes_before).isoformat().replace("+00:00", "Z")
    data: dict[str, object] = {
        "event_id": f"ev-{event_type}-{minutes_before}",
        "event_type": event_type,
        "occurred_at": when,
        "project": "example/shop",
        "issue": ISSUE,
        "attempt": attempt,
        "payload": payload or {},
    }
    return LogRecord.from_dict(data)


def _started(attempt: int, minutes_before: float) -> LogRecord:
    """A started record: the engine, model and node of one attempt."""
    payload = {"engine": "opencode", "model": "deepseek-v4-flash", "node": "local", "of": 3, "failures": 0}
    return _rec("delivery.started", minutes_before, payload, attempt=attempt)


def _finished(attempt: int, minutes_before: float, outcome: str) -> LogRecord:
    """A finished record with its outcome."""
    return _rec("delivery.finished", minutes_before, {"outcome": outcome, "reason": outcome}, attempt=attempt)


def story() -> list[Step]:
    """Issue 13 from ready to done, through every state of the vocabulary once."""
    log: list[LogRecord] = []

    def grow(*records: LogRecord) -> list[LogRecord]:
        log.extend(records)
        return list(log)

    picked = _rec("delivery.picked", 60, {"title": TITLE, "priority": 2, "reason": "highest_priority"})
    asked = _rec("operator.asked", 20, {"kind": "question", "asks": "Round or cut?"}, attempt=1)
    answered = _rec("operator.answered", 18, {"asked_event": asked.event_id, "kind": "question"})
    return [
        Step("ready", grow(), _StatusFacts(), {"is_pick": True}),
        Step(
            "running",
            grow(picked, _started(1, 59)),
            _StatusFacts("running", events=("session.started",)),
            {"attempt": 1},
        ),
        Step(
            "quiet",
            grow(_rec("delivery.quiet", 30, {"silent_s": 600}, attempt=1)),
            _StatusFacts("running", events=("session.started", "delivery.quiet")),
            {"attempt": 1, "seen_at": "2026-12-02T08:50:00Z"},
        ),
        Step(
            "checking",
            grow(_rec("pr.opened", 25, {"pr": 44}, attempt=1)),
            _StatusFacts("completed", has_open_pr=True),
            {"attempt": 1},
        ),
        Step(
            "failed",
            grow(_finished(1, 22, "failed")),
            _StatusFacts("failed"),
            {"attempt": 1, "failed_attempts": 1},
        ),
        Step(
            "needs you",
            grow(asked),
            _StatusFacts("waiting"),
            {"needs": {"kind": "question", "since": "2026-12-02T09:11:00Z"}},
        ),
        Step(
            "waiting",
            grow(answered, _started(2, 15), _finished(2, 12, "stopped")),
            _StatusFacts("completed", ended_at=_at(60 * 24), labels=frozenset()),
        ),
        Step(
            "partial",
            grow(_started(3, 10), _finished(3, 5, "partial")),
            _StatusFacts(labels=frozenset({"ready", "partial"})),
        ),
        Step("done", grow(_rec("pr.merged", 1, {"pr": 44})), _StatusFacts("completed", ended_at=_at(1))),
    ]


# --------------------------------------------------------------------------
# The three surfaces
# --------------------------------------------------------------------------


class _Store:
    """The stored events of the delivery's one attempt, as ``dev-org status`` reads them."""

    def __init__(self, event_types: tuple[str, ...]) -> None:
        """Keep one recent event of each type, oldest first."""
        self.events = [
            Event(
                id=f"ev-{n}",
                event_type=kind,
                organization_id="o",
                project_id="p",
                task_id="t-13",
                attempt_id="a-13",
                source="dev-org",
                occurred_at=_at(len(event_types) - n),
            )
            for n, kind in enumerate(event_types)
        ]

    def all_tasks(self) -> list[Task]:
        """No task is read here: the one issue is placed on its own."""
        return []

    def attempts_for_task(self, task_id: str) -> list[Attempt]:
        """No attempt is read here: the step hands its attempt in."""
        del task_id
        return []

    def events_for_task(self, task_id: str) -> list[Event]:
        """The task's events, which are the attempt's."""
        del task_id
        return self.events

    def events_for_attempt(self, attempt_id: str) -> list[Event]:
        """The attempt's events."""
        del attempt_id
        return self.events

    def save_attempt(self, attempt: Attempt) -> None:
        """Nothing is written back in a view test."""

    def append_event(self, event: Event) -> None:
        """Nothing is written back in a view test."""


def status_word(step: Step) -> str | None:
    """The word ``dev-org status`` draws on the delivery's second line."""
    facts = step.status
    body = "## Expected files\n\n- src/shop/prices.py\n"
    issue = BoardIssue(
        external_id=str(ISSUE), title=TITLE, labels=facts.labels, has_open_pr=facts.has_open_pr, body=body
    )
    attempt = None
    if facts.attempt is not None:
        attempt = Attempt(
            id="a-13", task_id="t-13", status=facts.attempt, started_at=_at(59), ended_at=facts.ended_at
        )
    block, entry = _place(issue, attempt, _Store(facts.events), NOW)
    lines = entry_lines(entry, _View(now=NOW, width=80, ascii_marks=False), needs_you=block == "needs_you")
    return word_at_start(lines[1])


def tmux_word(step: Step) -> str | None:
    """The word the delivery's tmux window draws after ``#13`` on its first row.

    The window is drawn a minute after the step's newest record, as the
    window redraws while the delivery moves on.
    """
    newest = max((datetime.fromisoformat(record.occurred_at) for record in step.log), default=NOW)
    window = DeliveryInput(
        records=step.log, issue=ISSUE, width=80, height=24, read_at=newest + timedelta(minutes=1)
    )
    rows = render_delivery_window(window)
    return word_after(rows[0], f"#{ISSUE} ")


def _shop_at(step: Step, tmp_path: Path) -> Path:
    """A copy of the example shop whose board holds issue 13 at the step's state."""
    shop = tmp_path / step.state.replace(" ", "-")
    shutil.copytree(SHOP, shop)
    board = json.loads((shop / "board.json").read_text())
    for issue in board["issues"]:
        if issue.get("issue") == ISSUE:
            issue.update({"state": step.state, "since": "2026-12-02T09:00:00Z", "needs": None, **step.voice})
    (shop / "board.json").write_text(json.dumps(board, indent=2) + "\n")
    return shop


def voice_words(step: Step, tmp_path: Path) -> dict[str, str | None]:
    """The word ``devorg_delivery`` returns in its fields, and the word it speaks."""
    answer = LookService(fixture_dir=_shop_at(step, tmp_path)).call("devorg_delivery", {"issue": ISSUE})
    issue = answer["data"].get("issue_object") or {}
    shown = str(issue.get("state"))
    return {
        "devorg_delivery": shown if shown in STATES else None,
        "devorg_delivery say": spoken_word(build_say(answer), "prices"),
    }


def words_of(step: Step, tmp_path: Path) -> dict[str, str | None]:
    """The word each surface gives the delivery at one step."""
    return {"status": status_word(step), "tmux": tmux_word(step), **voice_words(step, tmp_path)}


def disagreements(state: str, words: dict[str, str | None]) -> list[str]:
    """One line for each surface whose word is not the state's own word, naming both words."""
    want = cli_view.state_word(state)
    return [
        f"{surface} spells the state {state!r} as {word!r}, not {want!r}"
        for surface, word in words.items()
        if word != want
    ]


# --------------------------------------------------------------------------
# The tests
# --------------------------------------------------------------------------


def test_the_story_passes_every_state_once() -> None:
    """The fixture delivery meets each state of the vocabulary exactly once."""
    assert sorted(step.state for step in story()) == sorted(STATES)


@pytest.mark.parametrize("step", story(), ids=lambda step: step.state)
def test_status_tmux_and_voice_say_each_state_with_one_word(step: Step, tmp_path: Path) -> None:
    """AC 1: at each state, status, the tmux window and ``devorg_delivery`` give the same word."""
    assert disagreements(step.state, words_of(step, tmp_path)) == []


def test_a_surface_with_its_own_spelling_is_named_with_both_words() -> None:
    """AC 2: a surface that spells a state its own way fails, naming the surface, the state and both words."""
    found = disagreements(
        "needs you", {"status": "needs you", "tmux": "needs-you", "devorg_delivery": "needs you"}
    )
    assert found == ["tmux spells the state 'needs you' as 'needs-you', not 'needs you'"]


def test_a_tmux_row_in_its_own_words_is_read_as_no_state_word() -> None:
    """AC 2: a drawn row whose word is not a state word is caught, not passed over."""
    word = word_after("? #13 asking                        since 09:11", "#13 ")
    assert word is None
    assert disagreements("needs you", {"tmux": word}) == [
        "tmux spells the state 'needs you' as None, not 'needs you'"
    ]
