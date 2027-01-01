"""One draft that will not close never stops the others (issue #2691).

A draft whose issue is closed holds files other work needs, so each merge pass
closes it. These tests give that step a board that refuses one close, and a
board whose closed issues cannot be read.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.merge.drafts import dead_draft
from dev_org.core.merge.drafts.dead_draft import drop_dead_drafts
from dev_org.core.merge.steps.merge import PullRequest

type Record = tuple[str, dict[str, object], str]

FIRST = PullRequest(
    number="586", branch="devorg/462-first", author="dev-org-app[bot]", draft=True, partial=True
)
SECOND = PullRequest(
    number="587", branch="devorg/463-second", author="dev-org-app[bot]", draft=True, partial=True
)


class _Gateway:
    """A board where every issue is closed; it can refuse one close, or the read."""

    def __init__(self, *, refuses: str = "", unreadable: bool = False) -> None:
        self.refuses = refuses
        self.unreadable = unreadable
        self.closed: list[str] = []

    def closed_issue_numbers(self, *, issues: list[str]) -> set[str]:
        if self.unreadable:
            reason = "board is down"
            raise OSError(reason)
        return set(issues)

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        del branch, head_sha
        if pr == self.refuses:
            reason = "403"
            raise RuntimeError(reason)
        self.closed.append(pr)
        return f"partial/{issue}/tag"


def _drop(gateway: _Gateway) -> tuple[list[PullRequest], list[Record]]:
    """The drafts still open after the step the merge pass runs, and what it recorded."""
    records: list[Record] = []
    kept = drop_dead_drafts(gateway, [FIRST, SECOND], lambda *entry: records.append(entry))
    return kept, records


def test_a_failed_close_does_not_stop_the_next_draft() -> None:
    """The refused draft stays in the list; the one after it is closed and leaves it."""
    gateway = _Gateway(refuses="586")

    still_open, records = _drop(gateway)

    assert gateway.closed == ["587"]
    assert still_open == [FIRST]
    assert records == [
        (
            "merge.dead_draft_failed",
            {"pr": "586", "branch": "devorg/462-first", "issue": "462"},
            "draft PR #586 could not be closed: 403",
        ),
        (
            "merge.dead_draft_closed",
            {"pr": "587", "branch": "devorg/463-second", "issue": "463", "tag": "partial/463/tag"},
            (
                "closed draft PR #587 and deleted devorg/463-second under tag partial/463/tag: "
                "its issue #463 is closed"
            ),
        ),
    ]


def test_an_unreadable_board_leaves_every_draft_open() -> None:
    """Without knowing which issues are closed, nothing is closed and one record says why."""
    gateway = _Gateway(unreadable=True)

    still_open, records = _drop(gateway)

    assert gateway.closed == []
    assert still_open == [FIRST, SECOND]
    assert records == [("merge.dead_draft_unread", {}, "closed issues could not be read: board is down")]


def test_the_dead_draft_steps_stay_within_complexity_ten() -> None:
    """Reading the closed issues and closing one draft are steps of their own, and none is tangled."""
    tree = ast.parse(pathlib.Path(dead_draft.__file__).read_text(encoding="utf-8"))
    functions = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]

    assert {"_closed_issues", "_close_draft"} <= {node.name for node in functions}
    assert [(node.name, complexity(node)) for node in functions if complexity(node) > 10] == []
