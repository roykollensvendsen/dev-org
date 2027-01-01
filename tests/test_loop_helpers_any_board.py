"""Two helpers of the work loop act through any board, not only GitHub (issue #3574).

Each stand-in below offers only the operations the helper's contract names,
and does not inherit from the GitHub code.
"""

from __future__ import annotations

from dev_org.core.board.loop.already_on_main import MergedWork
from dev_org.entries.commands.work.already_on_main import already_on_main
from dev_org.entries.commands.work.groom_apply import standing_applier
from dev_org.model.backlog.backlog_groom import GROOM_MARKER, GroomNeed
from dev_org.model.board.board import BoardIssue

BODY = (
    "## Why\n\nBecause.\n\n## Acceptance criteria\n\n- [ ] 1. It works.\n\n"
    "## Expected files\n\n- src/dev_org/x.py\n"
)
PROPOSED = f"An idle lane proposes.\n\n## Depends on\n\n- nothing\n\n{GROOM_MARKER}\n"


class _SplitOnly:
    """The operations only a split uses; a groomed section must reach none of them."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        raise AssertionError(external_id)

    def fetch_changes(self) -> list[dict[str, object]]:
        raise AssertionError

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        raise AssertionError(title, body, labels, milestone)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        raise AssertionError(external_id, body)

    def open_pr_for_issue(self, external_id: str) -> dict[str, object] | None:
        raise AssertionError(external_id)

    def set_issue_labels(self, external_id: str, labels: tuple[str, ...]) -> None:
        raise AssertionError(external_id, labels)

    def mark_pr_ready(self, pr: str) -> None:
        raise AssertionError(pr)


class _StandingBoard(_SplitOnly):
    """A board with one proposed section, recording what is written to it."""

    def __init__(self) -> None:
        self.bodies: dict[str, object] = {}
        self.labels: list[tuple[str, str]] = []

    def issue_comments(self, external_id: str) -> list[str]:
        assert external_id == "12"
        return [PROPOSED]

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.bodies[external_id] = fields["body"]

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.append((external_id, label))


def test_a_groomed_section_is_applied_through_any_board() -> None:
    board = _StandingBoard()
    labels = frozenset({"type:delivery", "prio:2"})
    issue = BoardIssue(external_id="12", title="Do one thing", body=BODY, labels=labels)

    assert standing_applier(lambda: board)(GroomNeed(issue, "groom", ("Depends on",)))

    written = str(board.bodies["12"])
    assert written.startswith(BODY.rstrip())
    assert "## Depends on\n\n- nothing" in written
    assert board.labels == [("12", "ready")]


class _MergedBoard:
    """A board that knows one merged change, recording what the stop does to an issue."""

    def __init__(self) -> None:
        self.reads = 0
        self.calls: list[tuple[str, str, object]] = []

    def comment(self, external_id: str, body: str) -> None:
        self.calls.append(("comment", external_id, body))

    def remove_label(self, external_id: str, label: str) -> None:
        self.calls.append(("remove_label", external_id, label))

    def close_as_duplicate(self, external_id: str, of_issue: int) -> None:
        self.calls.append(("close", external_id, of_issue))

    def merged_work(self) -> list[tuple[int, int, frozenset[str]]]:
        self.reads += 1
        return [(1652, 1660, frozenset({"src/dev_org/x.py"}))]


def test_the_merged_work_is_read_through_any_board() -> None:
    board = _MergedBoard()
    stop = already_on_main(board)
    assert board.reads == 0  # read only once a verdict needs it

    note = "The work is already on main in commit 3f2a9c1."
    verdict = stop.consider("GH-12", "No commits between main and the branch", note, ["src/dev_org/x.py"])

    assert verdict is not None
    assert verdict.duplicate == MergedWork(1652, 1660, frozenset({"src/dev_org/x.py"}))
    assert board.reads == 1
    assert board.calls[1:] == [("remove_label", "GH-12", "ready"), ("close", "GH-12", 1652)]
