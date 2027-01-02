"""Issue #6736: grooming carries out its own split, and leaves the owner's to ``dev-org approve``.

BOARD-R53 lets an idle lane carry out a split dev-org proposed on its own,
with no ``dev-org approve`` and no ``needs:human`` (issue #2147). A split the
owner asked for with ``needs:split`` (BOARD-R49) still waits for the yes.
The rounds run as the ``work`` loop runs them: the split pass flags the
issue, the idle lane proposes through a scripted engine, and the next idle
pass carries the proposal out through the loop's own applier. The board is
in memory and the engine a lambda, so nothing reaches GitHub (BOX-R7).
"""

from __future__ import annotations

import ast
import json
from datetime import UTC, datetime
from pathlib import Path

from dev_org.adapters.agents.groom_proposer import GroomProposer
from dev_org.core.plan.groom.groom_step import GroomStep
from dev_org.core.plan.slices.split import carry_out_split, flag_split_needs
from dev_org.core.plan.slices.split.tests.split_board import FakeBoard
from dev_org.entries.commands.work.groom_apply import standing_applier
from dev_org.model.backlog.backlog_groom import groom_idle_lane
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring.groom_split import SPLIT_STEPS

NUMBER = 40
NOW = datetime(2027, 1, 1, 9, 0, tzinfo=UTC)
TITLE = "Orders can be exported as a spreadsheet"
CRITERIA = (
    "The page has an Export button.",
    "The file names every column.",
    "One row per line.",
    "Rows add up to the total.",
    "The file opens in a spreadsheet program.",
)

#: The scripted engine's answer: two parts of the five criteria, each with its files.
ANSWER = (
    "```json\n"
    + json.dumps(
        {
            "issue": NUMBER,
            "parts": [
                {
                    "part": 1,
                    "criteria": [1, 2, 3],
                    "title": "Export orders as a file",
                    "expected_files": ["a.py"],
                },
                {
                    "part": 2,
                    "criteria": [4, 5],
                    "title": "Check the exported totals",
                    "expected_files": ["b.py"],
                    "depends_on_parts": [1],
                },
            ],
        }
    )
    + "\n```\n"
)


class GroomBoard(FakeBoard):
    """The split tests' in-memory board, with the two label writes the split pass uses."""

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to the issue."""
        labels = self.labels_of(int(external_id))
        self.set_issue_labels(external_id, (*labels, label))

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Take one label off the issue."""
        labels = self.labels_of(int(external_id))
        self.set_issue_labels(external_id, tuple(found for found in labels if found != label))


def body() -> str:
    lines = ["## Why", "", "Orders cannot be exported.", "", "## Acceptance criteria", ""]
    lines += [f"- [ ] {n}. {text}" for n, text in enumerate(CRITERIA, start=1)]
    lines += ["", "## Expected files", "", "- a.py", "- b.py", "", "## Depends on", "", "- nothing", ""]
    return "\n".join(lines)


def seeded(labels: list[str]) -> GroomBoard:
    board = GroomBoard()
    board.seed(NUMBER, title=TITLE, body=body(), labels=["type:delivery", "prio:2", "ready", *labels])
    return board


def on_board(board: GroomBoard) -> list[BoardIssue]:
    issue = board.read_issue(str(NUMBER))
    return [
        BoardIssue(
            external_id=str(NUMBER),
            title=TITLE,
            labels=frozenset(board.labels_of(NUMBER)),
            body=str(issue["body"]),
        )
    ]


def groom_round(board: GroomBoard) -> list[str]:
    """One idle pass as the ``work`` loop wires it; returns the events it journaled."""
    events: list[str] = []
    propose = GroomProposer(board, lambda _prompt: ANSWER, split=SPLIT_STEPS)
    step = GroomStep(propose, apply=standing_applier(lambda: board))
    groom_idle_lane(on_board(board), step, lambda kind, _data: events.append(kind), lane_free=True)
    return events


def every_label(board: GroomBoard) -> set[str]:
    return {label for number in board.issues for label in board.labels_of(number)}


def test_grooming_carries_out_its_own_split_with_no_approve_and_no_person() -> None:
    board = seeded([])
    flag_split_needs(board, on_board(board))  # the loop's split pass: dev-org adds needs:split itself

    assert "backlog.split_proposed" in groom_round(board)
    assert "split.carried_out" in groom_round(board)

    created = sorted(number for number in board.issues if number != NUMBER)
    assert [board.issues[number]["title"] for number in created] == [
        "Export orders as a file",
        "Check the exported totals",
    ]
    parent = str(board.issues[NUMBER]["body"])
    assert all(f"#{number}" in parent for number in created)
    assert "needs:split" not in board.labels_of(NUMBER)
    assert "needs:human" not in every_label(board)


def test_a_split_the_owner_asked_for_waits_for_approve() -> None:
    board = seeded(["needs:split"])  # the owner's own label (BOARD-R49)
    flag_split_needs(board, on_board(board))

    assert "backlog.split_proposed" in groom_round(board)
    assert "split.carried_out" not in groom_round(board)
    assert list(board.issues) == [NUMBER]
    assert "needs:split" in board.labels_of(NUMBER)

    assert carry_out_split(board, NUMBER, now=NOW).status == "carried_out"  # the owner's yes
    assert len(board.issues) == 3


def test_the_rounds_use_only_an_in_memory_board_and_a_scripted_engine() -> None:
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    imported = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    reached = {name for name in imported if "github" in name or "gateway" in name or "claude" in name}
    assert not reached
    assert "lambda _prompt: ANSWER" in Path(__file__).read_text(encoding="utf-8")
