"""Issue #1243: the running loop supplies the idle lane's groom step.

Issue #1224 added the step to the core, but nothing that runs the loop set
it. These tests start the loop through ``dev-org work --loop`` with a
stand-in engine and board, and show an idle lane writing a proposal.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

import pytest

from dev_org.adapters.agents.groom_proposer import GroomProposer, split_comment
from dev_org.core.board.loop import loop_handover
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.limits import parse_limits
from dev_org.core.plan.slices.split.proposal import SPLIT_MARKER, newest_proposal
from dev_org.entries.commands import work
from dev_org.model.backlog.backlog_groom import GROOM_MARKER, GroomNeed
from dev_org.model.board.board import BoardIssue
from dev_org.service.board import stuck_pr_wiring
from dev_org.service.delivery import engine_facts
from dev_org.service.hosts import board_wiring
from dev_org.service.loop import loop_events
from dev_org.service.loop.loop_wiring.groom_split import SPLIT_STEPS

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n- [ ] 2. Two.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)
#: An issue to split: four criteria, so each part keeps two (issue #2097).
SPLIT_BODY = BODY.replace("- [ ] 2. Two.\n", "- [ ] 2. Two.\n- [ ] 3. Three.\n- [ ] 4. Four.\n")
ANSWER = (
    "```json\n"
    + json.dumps(
        {
            "issue": 9,
            "parts": [
                {"part": 1, "criteria": [1, 2], "title": "First half", "expected_files": ["src/x.py"]},
                {"part": 2, "criteria": [3, 4], "title": "Second half", "depends_on_parts": [1]},
            ],
        }
    )
    + "\n```\n"
)


class Board:
    """A stand-in board: comments per issue, kept in memory."""

    def __init__(self, comments: dict[str, list[str]] | None = None) -> None:
        self.comments = comments or {}

    def issue_comments(self, external_id: str) -> list[str]:
        return list(self.comments.get(external_id, []))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.setdefault(external_id, []).append(body)


class Engine:
    """A stand-in engine that records each brief and gives one answer."""

    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.briefs: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.briefs.append(prompt)
        return self.answer


def split_issue() -> BoardIssue:
    labels = frozenset({"ready", "type:delivery", "prio:1", "needs:split"})
    return BoardIssue(external_id="9", title="issue 9", labels=labels, body=SPLIT_BODY)


def test_dev_org_work_loop_sets_an_idle_lane_that_writes_a_split_proposal(monkeypatch: pytest.MonkeyPatch):
    board, engine = Board(), Engine(ANSWER)
    events: list[tuple[str, dict[str, object]]] = []
    started: list[str] = []
    built: list[BoardLoop] = []

    def loop_from_the_command(**kwargs: Any) -> BoardLoop:
        # The command's own fetch and event sink; the rest of the rig stays out.
        loop = BoardLoop(
            fetch=kwargs["fetch"],
            deliver=lambda i: started.append(i.external_id),
            on_event=kwargs["on_event"],
        )
        built.append(loop)
        return loop

    def one_cycle(_args: argparse.Namespace, loop: BoardLoop) -> int:
        loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
        return 0

    monkeypatch.setattr(board_wiring, "ensure_loop_labels", lambda _repo: None)
    monkeypatch.setattr(stuck_pr_wiring, "open_prs", lambda _repo: [])  # each look reads them (issue #6297)
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda _repo: [split_issue()])
    monkeypatch.setattr(
        loop_events, "loop_event_sink", lambda: lambda kind, payload: events.append((kind, payload))
    )
    monkeypatch.setattr(work, "BoardLoop", loop_from_the_command)
    monkeypatch.setattr(work, "_ready_limits", lambda: parse_limits(""))
    monkeypatch.setattr(work, "_groom_board", lambda _repo: board)
    monkeypatch.setattr(engine_facts, "claude_print", engine)
    monkeypatch.setattr(work, "_run_loop", one_cycle)
    monkeypatch.setattr(loop_handover, "claim", lambda: None)

    args = argparse.Namespace(
        dry_run=False, repo="owner/repo", loop=True, interval=0, max_concurrent=None, max_cycles=1
    )
    work.work(args)

    assert built[0].idle_groom is not None
    assert started == []
    assert ("backlog.split_proposed", {"external_id": "9", "title": "issue 9"}) in events
    [comment] = board.comments["9"]
    assert SPLIT_MARKER in comment
    found = newest_proposal([comment])
    assert found is not None
    assert [part.criteria for part in found[0].parts] == [(1, 2), (3, 4)]
    assert "Issue #9: issue 9" in engine.briefs[0]


def test_an_issue_that_already_has_a_proposal_is_passed_over():
    board = Board({"9": [f"older\n{SPLIT_MARKER}"]})
    engine = Engine(ANSWER)

    assert GroomProposer(board, engine, split=SPLIT_STEPS)(GroomNeed(split_issue(), "split")) is False
    assert engine.briefs == []


def test_a_groom_need_gets_the_engine_s_sections_under_the_groom_marker():
    board = Board()
    proposer = GroomProposer(board, Engine("## Expected files\n\n- src/y.py\n"), split=SPLIT_STEPS)

    groom_issue = BoardIssue(external_id="9", title="issue 9", labels=split_issue().labels, body=BODY)
    assert proposer(GroomNeed(groom_issue, "groom", ("Expected files",))) is True
    [comment] = board.comments["9"]
    assert "- src/y.py" in comment
    assert comment.rstrip().endswith(GROOM_MARKER)


def test_an_unreadable_split_answer_is_refused_and_nothing_is_posted():
    board = Board()

    with pytest.raises(ValueError, match="not JSON"):
        GroomProposer(board, Engine("no plan"), split=SPLIT_STEPS)(GroomNeed(split_issue(), "split"))
    with pytest.raises(ValueError, match="no parts"):
        split_comment("```json\n[]\n```", SPLIT_STEPS)
    assert board.comments == {}
