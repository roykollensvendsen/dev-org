"""The loop's own idle groom step takes back a stopped issue (issue #4109).

The other stopped-groom tests hand the round a step built in the test. This
one builds the step the way ``dev-org work --loop`` does, with only the
GitHub board stood in, so a stopped issue is groomed in the real flow.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING, Any

from dev_org.cli import GROOM_PARTS
from dev_org.core.plan.groom.idle_groom_round import groom_after_empty_look
from dev_org.entries.commands.work import work_groom
from dev_org.model.board.board import BoardIssue
from dev_org.model.results import attempt_count

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

#: No criterion names a test, so the groomer reads no git and cannot close it.
BODY = "## Why\n\nA coupling.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n- [ ] 2. Two.\n"
NOTE = (
    "**Needs you: stopped.** #2094 failed 3 of 3 attempts, so dev-org starts no more. "
    "The engine stopped early: `engine-stops-early`.\n\n"
    "Its branch `devorg/2094-cut-a-coupling` is pushed, so the work can be read."
)


class _Board:
    """A stand-in for the GitHub board: the stop's note, and what is written back."""

    def __init__(self) -> None:
        self.written: list[tuple[str, Any]] = []

    def issue_comments(self, external_id: str) -> list[str]:
        del external_id
        return [NOTE]

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id
        self.written.append(("comment", body))

    def add_issue_label(self, external_id: str, label: str) -> None:
        del external_id
        self.written.append(("add", label))

    def remove_issue_label(self, external_id: str, label: str) -> None:
        del external_id
        self.written.append(("remove", label))

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        del external_id
        self.written.append(("update", fields))


def test_the_loops_groom_step_rewrites_a_stopped_issue_from_its_kept_branch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The step ``dev-org work`` builds reads the stop's note and restarts the issue from its branch."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)  # its own attempt ledger
    monkeypatch.chdir(tmp_path)
    board = _Board()
    step = work_groom.idle_groom_step("owner/repo", lambda _repo: board, GROOM_PARTS)
    labels = frozenset({"stopped"})
    issue = BoardIssue(external_id="GH-2094", title="Cut a coupling", labels=labels, body=BODY)
    events: list[tuple[str, dict[str, object]]] = []
    groom_after_empty_look([issue], step, lambda kind, data: events.append((kind, data)), lane_free=True)
    groomed = [data for kind, data in events if kind == "backlog.stopped_groomed"]
    assert groomed == [
        {"external_id": "GH-2094", "action": "rewrite", "start_from": "devorg/2094-cut-a-coupling"}
    ]
    assert ("remove", "stopped") in board.written
    assert ("add", "ready") in board.written
    assert ("add", "needs:human") not in board.written
    # One last attempt: the ledger stands one failure short of the next stop (issue #4496).
    assert attempt_count.attempt_number(tmp_path / ".git" / "dev-org-retry", "GH-2094") == 3
