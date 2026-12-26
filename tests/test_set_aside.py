"""Work that gave up is set aside, not given to the owner (issue #4496)."""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

from tests.test_stopped_note_posted import _Rig

from dev_org import engine_choice
from dev_org.commands import groom_apply, work
from dev_org.core import groom_hold, issue_diagnosis
from dev_org.core.backlog_groom import GroomNeed
from dev_org.core.board import BoardIssue
from dev_org.core.flow import hold_failing_split, same_test_hold
from dev_org.core.idle_groom_round import groom_after_empty_look
from dev_org.core.labels import NEEDS_HUMAN_LABEL, NEEDS_SPLIT_LABEL, STOPPED_LABEL
from dev_org.core.stopped_groom import (
    EARLIER_HEADING,
    LAST_ROUND,
    STRONGEST,
    base_digest,
    base_text,
    choose,
    regroom_stopped,
)
from dev_org.loop_wiring.stopped_step import BoardStopped, diagnosis

if TYPE_CHECKING:
    import pytest

#: The four paths where the machinery gives up on an issue.
GIVE_UP_PATHS = (groom_hold, groom_apply, hold_failing_split, same_test_hold, issue_diagnosis)


@dataclass
class _Board:
    labels: list[tuple[str, str]] = field(default_factory=list)
    comments: list[str] = field(default_factory=list)

    def add_issue_comment(self, _external_id: str, body: str) -> None:
        self.comments.append(body)

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.append((external_id, label))


def test_every_give_up_path_adds_stopped_and_never_needs_human() -> None:
    """Acceptance 1: each path's label is ``stopped``; naming ``needs:human`` in its code fails."""
    assert hold_failing_split.HOLD_LABEL == STOPPED_LABEL
    assert same_test_hold.HOLD_LABEL == STOPPED_LABEL
    board = _Board()
    issue = BoardIssue(external_id="863", title="t", labels=frozenset({"ready"}))
    need = GroomNeed(issue=issue, kind="split")
    held = groom_hold.FailedProposals(hold=groom_apply.holder(lambda: board))
    for _ in range(groom_hold.MAX_FAILURES):
        held.failed(need, "no parts", lambda _name, _fields: None)
    assert board.labels == [("863", STOPPED_LABEL)]
    assert NEEDS_HUMAN_LABEL not in board.comments[0]
    for module in GIVE_UP_PATHS:
        source = inspect.getsource(module)
        assert "NEEDS_HUMAN_LABEL" not in source, module.__name__
        assert "HUMAN_LABEL" not in source, module.__name__
        assert '"needs:human"' not in source, module.__name__


def test_each_hold_names_the_cause_the_set_aside_records() -> None:
    """Acceptance 2: the groomer reads a real cause from each hold's comment, not a vague one."""
    issue = BoardIssue(external_id="863", title="t", labels=frozenset({"ready"}))
    attempt = same_test_hold.Attempt("12", "abc", frozenset({"test_one"}))
    split = hold_failing_split.FailingSplit("863", 3, "no parts")
    comments = {
        "split-keeps-failing": groom_hold.hold_comment(GroomNeed(issue=issue, kind="split"), "no parts"),
        "groom-keeps-failing": groom_hold.hold_comment(GroomNeed(issue=issue, kind="groom"), "no parts"),
        "same-test-fails": same_test_hold.hold_comment(
            same_test_hold.SameTest("863", "test_one", (attempt,))
        ),
    }
    assert {cause: diagnosis([comment]) for cause, comment in comments.items()} == {c: c for c in comments}
    assert diagnosis([hold_failing_split.hold_comment(split)]) == "split-keeps-failing"


BODY = "## Why\n\nA coupling.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n"
STOP = "**Needs you** The attempts stopped with `engine-stops-early`."
STOP_NOTE = "**Needs you: stopped.** #2094 failed 3 of 3 attempts, so dev-org starts no more."


@dataclass
class _StoppedBoard:
    """A board with one issue's comments, labels and body, and the state of other issues."""

    body: str = BODY
    comments: list[str] = field(default_factory=lambda: ["Criterion 1 needs the gateway.", STOP])
    labels: set[str] = field(default_factory=lambda: {STOPPED_LABEL})
    closed: set[str] = field(default_factory=set)

    def issue_comments(self, _external_id: str) -> list[str]:
        return list(self.comments)

    def add_issue_comment(self, _external_id: str, body: str) -> None:
        self.comments.append(body)

    def add_issue_label(self, _external_id: str, label: str) -> None:
        self.labels.add(label)

    def remove_issue_label(self, _external_id: str, label: str) -> None:
        self.labels.discard(label)

    def update_issue(self, _external_id: str, fields: dict[str, object]) -> None:
        self.body = str(fields.get("body", self.body))

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"state": "closed" if external_id in self.closed else "open"}

    def stop_again(self) -> None:
        """The last attempt failed too: the delivery labels the issue ``stopped`` again."""
        self.labels = {STOPPED_LABEL}
        self.comments.append(STOP)


@dataclass
class _Groomer:
    """The idle groomer's stopped round on the fake board, with its journal."""

    board: _StoppedBoard
    journal: list[tuple[str, dict[str, object]]] = field(default_factory=list)

    def run(self) -> list[str]:
        stopped = BoardStopped(lambda: self.board, Path())
        step = SimpleNamespace(read_stopped=stopped.read_stopped, write_stopped=stopped.write_stopped)
        issue = BoardIssue(
            external_id="2094", title="t", labels=frozenset(self.board.labels), body=self.board.body
        )
        made = regroom_stopped([issue], step, lambda name, fields: self.journal.append((name, fields)))
        return [choice.action for choice in made]

    def events(self, name: str) -> list[dict[str, object]]:
        return [fields for event, fields in self.journal if event == name]


def _set_aside_groomer() -> _Groomer:
    """A groomer whose issue had its last round, failed it, and was set aside."""
    groomer = _Groomer(_StoppedBoard())
    groomer.run()
    groomer.board.stop_again()
    groomer.run()
    return groomer


def test_a_stopped_issue_gets_one_strongest_round_and_is_then_set_aside() -> None:
    """Acceptance 2: one fresh attempt on the strongest engine, then set aside with its cause."""
    board = _StoppedBoard()
    groomer = _Groomer(board)
    stopped = BoardStopped(lambda: board, Path())
    first = choose(stopped.read_stopped(BoardIssue("2094", "t", frozenset({STOPPED_LABEL}), body=BODY)))
    assert first is not None
    assert (first.attempts_allowed, first.engine, first.fresh_session) == (1, STRONGEST, True)
    assert groomer.run() == ["rewrite"]
    assert "ready" in board.labels
    assert "`engine-stops-early`" in board.body
    assert "> Criterion 1 needs the gateway." in board.body
    board.stop_again()
    assert groomer.run() == ["set_aside"]
    assert board.labels == {STOPPED_LABEL}
    assert groomer.events("backlog.set_aside") == [
        {"external_id": "2094", "cause": "engine-stops-early", "waits_for": ""}
    ]
    assert groomer.run() == []
    assert board.labels == {STOPPED_LABEL}


def test_a_set_aside_issue_comes_back_when_its_text_changes_or_its_wait_closes() -> None:
    """Acceptance 3: a new text or a closed awaited issue brings it back; nothing else does."""
    edited = _set_aside_groomer()
    edited.board.body = edited.board.body.replace("A coupling.", "A coupling, cut at the gateway.")
    assert edited.run() == ["return"]
    assert "ready" in edited.board.labels
    assert STOPPED_LABEL not in edited.board.labels
    waiting = _Groomer(_StoppedBoard(comments=["x", STOP + " It waits for lesson issue #4400."]))
    waiting.run()
    waiting.board.stop_again()
    assert waiting.run() == ["set_aside"]
    assert waiting.events("backlog.set_aside")[0]["waits_for"] == "4400"
    assert waiting.run() == []
    waiting.board.closed.add("4400")
    assert waiting.run() == ["return"]
    # After its return round fails too, it is set aside again rather than kept in rounds.
    waiting.board.stop_again()
    assert waiting.run() == ["set_aside"]
    # Issue #4400 is closed already, so the new set-aside waits for no issue and the rounds end.
    assert waiting.events("backlog.set_aside")[1]["waits_for"] == ""
    assert waiting.run() == []


def test_the_loop_runs_the_last_round_once_on_the_strongest_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acceptance 2: the loop's own groom step pins the engine, and one real failed attempt stops it."""
    board = _StoppedBoard()
    monkeypatch.setattr(work, "_groom_board", lambda _repo: board)
    step = work.idle_groom_step("owner/repo")

    def groom() -> None:
        issue = BoardIssue("2783", "t", frozenset(board.labels), body=board.body)
        groom_after_empty_look([issue], step, lambda _name, _fields: None, lane_free=True)

    rig = _Rig(tmp_path, monkeypatch)
    for _ in range(3):
        rig.crash()
    assert len(rig.board.notes()) == 1

    groom()
    choice = engine_choice.choose_engine(
        labels=board.labels, configured="opencode", attempts=(), claude_today=0, claude_cap=3
    )
    assert choice.engine == "claude-code"
    assert {"ready"} <= board.labels
    assert STOPPED_LABEL not in board.labels

    read = rig.board.read_issue
    monkeypatch.setattr(rig.board, "read_issue", lambda number: {**read(number), "body": board.body})
    rig.crash()  # the fourth failure in all, and the only one the last round allows
    assert len(rig.board.notes()) == 2
    assert "failed 1 of 1 attempts" in " ".join(rig.board.notes()[-1].split())
    assert rig.board.labels() == [STOPPED_LABEL, STOPPED_LABEL]

    board.stop_again()
    groom()
    assert board.labels == {STOPPED_LABEL}
    assert "is set aside" in board.comments[-1]


def test_an_issue_whose_split_failed_gets_its_last_round_instead_of_a_new_split() -> None:
    """A too-big issue is split once; when that split fails, the last round is free to be picked."""
    groomer = _Groomer(_StoppedBoard(comments=["Every attempt hit `ran-out-of-time`.", STOP_NOTE]))
    assert groomer.run() == ["split"]
    assert NEEDS_SPLIT_LABEL in groomer.board.labels
    groomer.board.labels.add(STOPPED_LABEL)
    assert groomer.run() == ["rewrite"]
    assert groomer.board.labels == {"ready"}
    # The brief quotes the engine's report, never the groomer's own comment on the split.
    assert "> Every attempt hit `ran-out-of-time`." in groomer.board.body


def test_text_around_the_earlier_attempts_section_counts_and_is_kept() -> None:
    """Acceptance 3: a person's text below the section is a change; dev-org's file list is not."""
    groomer = _set_aside_groomer()
    groomer.board.body += "\n## Actual files\n\n- src/a.py\n"
    assert groomer.run() == []
    groomer.board.body += "\n## Notes\n\nUse the gateway.\n"
    assert groomer.run() == ["return"]
    assert "Use the gateway." in groomer.board.body
    assert groomer.board.body.count(EARLIER_HEADING) == 1
    assert LAST_ROUND not in base_text(groomer.board.body)


def test_a_person_brings_a_set_aside_issue_back_by_taking_the_label_off() -> None:
    """Acceptance 3: without ``stopped`` the issue is still ready, and the groomer leaves it be."""
    groomer = _Groomer(_StoppedBoard())
    groomer.run()
    groomer.board.labels.add(STOPPED_LABEL)
    assert groomer.run() == ["set_aside"]
    groomer.board.labels.discard(STOPPED_LABEL)
    assert groomer.run() == []
    assert groomer.board.labels == {"ready"}
    assert base_digest(groomer.board.body) == base_digest(BODY)
