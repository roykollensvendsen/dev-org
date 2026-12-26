"""Work that gave up is set aside, not given to the owner (issue #4496)."""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field

from dev_org.commands import groom_apply
from dev_org.core import groom_hold, issue_diagnosis
from dev_org.core.backlog_groom import GroomNeed
from dev_org.core.board import BoardIssue
from dev_org.core.flow import hold_failing_split, same_test_hold
from dev_org.core.labels import NEEDS_HUMAN_LABEL, STOPPED_LABEL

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
