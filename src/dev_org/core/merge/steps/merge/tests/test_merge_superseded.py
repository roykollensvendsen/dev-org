"""The merge pass closes an open PR another merged PR already replaced (issue #3261).

On 23 December PR #3183 stood in conflict for hours although its issue was
delivered again as PR #3236, which merged. These tests build the pass as the
loop's service does and show the old PR is closed with a comment naming the
merged one, its branch kept, and never passed over again.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.merge.steps.merge import MergeService, MergeState, MergeStateStore, make_merge_policy
from dev_org.core.merge.steps.merge.superseded import close_superseded
from dev_org.core.merge.steps.merge.tests.test_merge_gates import _pr, _RefusingRebaseGateway
from dev_org.core.observe.flow.flow.losses import KINDS

if TYPE_CHECKING:
    from pathlib import Path

_DIRTY = {"state": "dirty", "failed_checks": []}


class _Board(_RefusingRebaseGateway):
    """A GitHub stand-in: issue #3204 closed by merged PR #3236, old PR #3183 still open and conflicted."""

    def __init__(self, closed: set[str]) -> None:
        super().__init__({"3183": dict(_DIRTY), "3300": dict(_DIRTY)}, refused={"3183", "3300"})
        self.closed_issues = closed
        self.comments: list[tuple[str, str]] = []
        self.updates: list[tuple[str, dict[str, object]]] = []
        self.deleted: list[str] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {
            "external_id": external_id,
            "state": "closed" if external_id in self.closed_issues else "open",
        }

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.updates.append((external_id, fields))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))

    def merged_pr_for_issue(self, *, issue: str) -> str | None:
        return "3236" if issue == "3204" else None

    def delete_remote_branch(self, branch: str) -> None:
        self.deleted.append(branch)


def _run(board: _Board, tmp_path: Path) -> list[str]:
    """One merge pass wired as the loop wires it; the event types it wrote."""
    events: list[str] = []
    gateway = GatewayService(
        board=board,  # type: ignore[arg-type]
        git=board,  # type: ignore[arg-type]
        merge=board,  # type: ignore[arg-type]
        policy=make_merge_policy(),
        ownership=lambda: True,
    )
    store = MergeStateStore(tmp_path / "merge.json")
    store.save(MergeState(shadow_rounds=0))
    service = MergeService(gateway=gateway, store=store, on_event=lambda kind, _payload: events.append(kind))
    service.run_once(
        [
            _pr(number="3183", branch="devorg/3204-find-quality-view", head_sha="a1"),
            _pr(number="3300", branch="devorg/3301-other-work", head_sha="b2"),
        ]
    )
    return events


def test_an_open_pr_is_closed_once_another_pr_for_its_issue_merged(tmp_path: Path) -> None:
    board = _Board(closed={"3204"})

    events = _run(board, tmp_path)

    assert "merge.superseded_closed" in events
    assert board.updates == [("3183", {"state": "closed"})]
    [(pr, body)] = board.comments
    assert pr == "3183"
    assert "PR #3236" in body
    assert "issue #3204" in body
    assert board.deleted == []  # the branch is kept


def test_a_conflicted_pr_of_a_closed_issue_is_closed_not_passed_over(tmp_path: Path) -> None:
    board = _Board(closed={"3204"})

    events = _run(board, tmp_path)

    unplaced = [kind for kind in events if kind == "merge.conflict_unplaced"]
    assert len(unplaced) == 1  # only PR #3300, whose issue is open, still waits for a step
    assert all(pr != "3300" for pr, _ in board.updates)


class _NoReplacement:
    """A gateway whose issue #3301 is closed, with no merged PR that delivered it (issue #6506)."""

    def __init__(self) -> None:
        self.closed: list[str] = []

    def closed_issue_numbers(self, *, issues: list[str]) -> list[str]:
        return [issue for issue in issues if issue == "3301"]

    def merged_pr_for_issue(self, *, issue: str) -> str | None:
        del issue
        return None

    def close_pr(self, *, pr: str, comment: str) -> None:
        del comment
        self.closed.append(pr)


def test_a_pr_whose_closed_issue_no_merged_pr_delivered_stays_open() -> None:
    gateway = _NoReplacement()
    records: list[tuple[str, dict[str, object]]] = []
    pr = _pr(number="3300", branch="devorg/3301-other-work")

    kept = close_superseded(gateway, [pr], lambda kind, data, _message: records.append((kind, data)))

    assert kept == [pr]
    assert gateway.closed == []
    [(kind, data)] = records
    assert kind == "merge.superseded_kept"
    assert "no merged pull request" in str(data["reason"])


#: The PRs of issue #6506's examples and their issues; each trace record had ``merged_pr: null``.
_EXAMPLES = {"6484": "6474", "6493": "6451", "6498": "6482", "6496": "6439"}


class _ExampleBoard(_Board):
    """The examples' board: every issue closed, and the search for a merged PR failing.

    A failed search keeps a ready PR away from the dead-draft step (GIT-R33), so
    the superseded step is the one that decides, as it did in the examples.
    """

    def merged_pr_for_issue(self, *, issue: str) -> str | None:
        message = f"closed pull requests of issue #{issue} unreadable"
        raise RuntimeError(message)


def _replay_examples(tmp_path: Path) -> tuple[_ExampleBoard, list[tuple[str, dict[str, object]]]]:
    """Two merge passes over the examples, as PR #6498 was seen twice; the board and the records."""
    board = _ExampleBoard(closed=set(_EXAMPLES.values()))
    board.statuses.update({pr: dict(_DIRTY) for pr in _EXAMPLES})
    records: list[tuple[str, dict[str, object]]] = []
    gateway = GatewayService(
        board=board,  # type: ignore[arg-type]
        git=board,  # type: ignore[arg-type]
        merge=board,  # type: ignore[arg-type]
        policy=make_merge_policy(),
        ownership=lambda: True,
    )
    store = MergeStateStore(tmp_path / "merge.json")
    store.save(MergeState(shadow_rounds=0))
    service = MergeService(
        gateway=gateway, store=store, on_event=lambda kind, data: records.append((kind, data))
    )
    prs = [_pr(number=pr, branch=f"devorg/{issue}-example", head_sha=pr) for pr, issue in _EXAMPLES.items()]
    service.run_once(prs)
    service.run_once(prs)
    return board, records


def test_the_examples_of_issue_6506_end_in_no_closed_unmerged_stop(tmp_path: Path) -> None:
    board, records = _replay_examples(tmp_path)

    kinds = [kind for kind, _ in records]
    assert not set(kinds) & set(KINDS["closed_unmerged"])
    assert board.updates == []
    kept = {str(data["pr"]) for kind, data in records if kind == "merge.superseded_kept"}
    assert kept == set(_EXAMPLES)


def test_no_pr_is_closed_while_its_issue_is_open(tmp_path: Path) -> None:
    board = _Board(closed=set())

    events = _run(board, tmp_path)

    assert "merge.superseded_closed" not in events
    assert board.updates == []
