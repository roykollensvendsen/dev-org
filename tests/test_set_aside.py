"""Work the machinery gave up on is set aside as ``stopped``, never handed to the owner (issue #4496)."""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_org.commands.groom_apply import holder
from dev_org.core.backlog_groom import GroomNeed
from dev_org.core.board import BoardIssue
from dev_org.core.flow import hold_failing_split, same_test_hold
from dev_org.core.labels import NEEDS_HUMAN_LABEL, STOPPED_LABEL

#: The four paths that once added ``needs:human`` without asking a question.
GIVE_UP_PATHS = (
    "src/dev_org/core/groom_hold.py",
    "src/dev_org/commands/groom_apply.py",
    "src/dev_org/core/flow/hold_failing_split.py",
    "src/dev_org/core/flow/same_test_hold.py",
    "src/dev_org/core/issue_diagnosis.py",
)

ROOT = Path(__file__).resolve().parents[1]


class _Board:
    def __init__(self) -> None:
        self.labels: list[tuple[str, str]] = []
        self.comments: list[tuple[str, str]] = []

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.append((external_id, label))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


@pytest.mark.parametrize("path", GIVE_UP_PATHS)
def test_no_give_up_path_names_the_owner_label(path: str) -> None:
    text = (ROOT / path).read_text(encoding="utf-8")
    assert "NEEDS_HUMAN_LABEL" not in text
    assert "HUMAN_LABEL" not in text
    assert "needs:human" not in text


def test_every_give_up_path_adds_stopped() -> None:
    assert hold_failing_split.HOLD_LABEL == STOPPED_LABEL != NEEDS_HUMAN_LABEL
    assert same_test_hold.HOLD_LABEL == STOPPED_LABEL
    board = _Board()
    issue = BoardIssue(external_id="863", title="t", labels=frozenset({"needs:split"}))
    holder(lambda: board)(GroomNeed(issue=issue, kind="split"), "why")  # type: ignore[arg-type]
    assert board.labels == [("863", STOPPED_LABEL)]
