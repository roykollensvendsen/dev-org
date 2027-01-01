"""An attempt out of time writes one ``split`` note on its issue (BOARD-R28 step 4, issue #6521).

Each test runs one whole ``deliver`` in a real git working copy with a bare
origin. A scripted engine commits a step, leaves its report with or without
a split of the rest, and runs out of time. An in-memory board keeps the
issue's body, labels and comments, so the note is read as GitHub would
show it.
"""

from __future__ import annotations

import json
import pathlib
from typing import TYPE_CHECKING, Any, cast

from dev_org.adapters.agents.protocol import DeliveryPartialError
from dev_org.core.delivery.steps.delivery import DeliveryRunner, endings
from dev_org.core.delivery.steps.delivery.tests.test_out_of_time_draft import _ReleasingGateway
from dev_org.core.delivery.steps.delivery.tests.test_partial_delivery_is_a_labelled_draft import (
    _commit_step,
    _repo,
)
from dev_org.core.plan.slices.split import SplitPart, SplitProposal, parse_proposal_comment, proposal_to_dict
from dev_org.model.board.lifecycle import attempt_outcome
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL

if TYPE_CHECKING:
    from collections.abc import Mapping

ISSUE = "GH-6521"

BODY = (
    "## Why\n\nExports cannot be downloaded yet.\n\n"
    "## Acceptance criteria\n\n"
    "- [ ] 1. The orders page has an Export button that downloads a spreadsheet.\n"
    "- [ ] 2. The spreadsheet names every order.\n"
    "- [ ] 3. The spreadsheet has one row for each order line.\n"
    "- [ ] 4. The order rows add up to the total.\n\n"
    "## Expected files\n\n- shop/export.py\n\n"
    "## Depends on\n\n- nothing\n"
)

PROPOSAL = SplitProposal(
    kind="split",
    parts=(
        SplitPart(part=1, criteria=(1, 2), issue=6521),
        SplitPart(
            part=2,
            criteria=(3, 4),
            title="The order spreadsheet has one row for each order line",
            depends_on=(6521,),
            expected_files=("shop/export.py",),
        ),
    ),
)


class _Board(_ReleasingGateway):
    """The releasing gateway with the issue's labels and comments kept in memory."""

    def __init__(self) -> None:
        """Start with the issue open, no comment and no label."""
        super().__init__()
        self.comments: list[str] = []
        self.labels: list[str] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue with its criteria and labels."""
        return {"external_id": external_id, "title": "Orders export", "body": BODY, "labels": self.labels}

    def issue_comments(self, external_id: str) -> list[str]:
        """The issue's comments, oldest first."""
        del external_id
        return list(self.comments)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Keep one comment."""
        del external_id
        self.comments.append(body)

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Keep one label once."""
        del external_id
        if label not in self.labels:
            self.labels.append(label)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Take one label off."""
        del external_id
        if label in self.labels:
            self.labels.remove(label)


class _ScriptedEngine:
    """Commits a step, leaves its report with the scripted split, and runs out of time."""

    def __init__(self, split: Mapping[str, object] | None) -> None:
        """Keep the split the report carries; None leaves the field out."""
        self.split = split

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Commit one step, write the report, then report the budget reached."""
        del task, attempt, mandate, budget
        head = _commit_step(workspace)
        report: dict[str, object] = {"schema": "dev-org.engine-report.v1", "intent": ["Export orders."]}
        if self.split is not None:
            report["split"] = dict(self.split)
        folder = pathlib.Path(workspace) / ".devorg"
        folder.mkdir(exist_ok=True)
        (folder / "report.json").write_text(json.dumps(report), encoding="utf-8")
        raise DeliveryPartialError(head, reason="the delivery ran out of time before the issue was complete")


def _deliver(
    tmp_path: pathlib.Path, board: _Board, split: Mapping[str, object] | None
) -> list[dict[str, Any]]:
    """Run one delivery of the issue out of time; the journal it wrote."""
    events: list[dict[str, Any]] = []
    runner = DeliveryRunner(
        workspace=_repo(tmp_path),
        gateway=cast("Any", board),
        engine=cast("Any", _ScriptedEngine(split)),
        engine_budget_s=60,
        worktrees_root=tmp_path / "trees",
        event_sink=events.append,
    )
    runner.claims_root = tmp_path / "claims"
    runner.deliver(external_id=ISSUE)
    return events


def _split_notes(board: _Board) -> list[str]:
    """The issue's comments of kind ``split``."""
    return [comment for comment in board.comments if comment.startswith("**Needs you: a split.**")]


def test_an_out_of_time_attempt_with_a_proposal_writes_one_split_note_holding_it(
    tmp_path: pathlib.Path,
) -> None:
    """AC1: the issue gets exactly one ``split`` note, and it holds the engine's proposal."""
    board = _Board()

    _deliver(tmp_path, board, proposal_to_dict(PROPOSAL))

    [note] = _split_notes(board)
    assert "#6521 ran out of time" in note
    assert "Proposed split, into two slices:" in note
    assert "\n    dev-org approve 6521\n" in note
    assert parse_proposal_comment(note) == PROPOSAL


def test_an_out_of_time_attempt_without_a_usable_proposal_asks_for_a_split_by_hand(
    tmp_path: pathlib.Path,
) -> None:
    """AC2: no usable proposal says ``No split is proposed.``, asks for a hand split, adds no needs:human."""
    board = _Board()
    broken = {"kind": "split", "parts": [{"part": 1, "criteria": [1, 2], "issue": 6521}]}

    _deliver(tmp_path, board, broken)

    [note] = _split_notes(board)
    assert "No split is proposed." in note
    assert "Split #6521 by hand" in note
    assert parse_proposal_comment(note) is None
    assert NEEDS_HUMAN_LABEL not in board.labels


def test_a_second_look_after_the_same_ending_writes_no_second_note(tmp_path: pathlib.Path) -> None:
    """AC3: running the same ending's note again finds the first and writes nothing."""
    board = _Board()
    events = _deliver(tmp_path, board, None)
    [ended] = [event for event in events if event.get("event_type") == "delivery.split_note_written"]

    run = endings.Run(ISSUE, str(ended["task_id"]), str(ended["attempt_id"]), events.append)
    note = endings.SplitNote(attempt_outcome(partial_reason="out of time"), None, "PR-1", 1)
    endings.write_split_note(run, board, note)

    assert len(_split_notes(board)) == 1
    assert events[-1]["event_type"] == "delivery.split_note_kept"
