"""Every branch shape dev-org makes names its issue, a diagnosis fix too (issue #5277).

On 27 December a flow diagnosis's fix branch ``devorg/diagnosis-5159-...`` was
read as the issue ``diagnosis``: the watch asked GitHub for ``issues/diagnosis``
six times, and the conflict step handed PR #5270 to a person although PR #5265
had already delivered issue #5159.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.gateway.board_read.reads import branch_issue_number
from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.merge.steps.merge import MergeService, MergeState, MergeStateStore, make_merge_policy
from dev_org.core.merge.steps.merge.conflict_duplicate import DUPLICATE_EVENT
from dev_org.core.merge.steps.merge.tests.test_merge_gates import _pr, _RefusingRebaseGateway
from dev_org.model.names.branches import is_diagnosis_branch, issue_number_from_branch

if TYPE_CHECKING:
    from pathlib import Path

_SHAPES = [
    ("devorg/5159-a-diagnosis-branch", "5159"),
    ("devorg-t-GH-5159-fix", "5159"),
    ("devorg/diagnosis-5159-tag-collision", "5159"),
    ("devorg/diagnosis-5159", "5159"),
    ("fix/5159-decimals", None),
    ("main", None),
    ("devorg/diagnosis-cause-only", None),
    ("", None),
]


@pytest.mark.parametrize(("branch", "issue"), _SHAPES)
def test_each_branch_shape_names_its_issue(branch: str, issue: str | None) -> None:
    assert issue_number_from_branch(branch) == issue
    assert branch_issue_number(branch) == (issue or "")


def test_only_a_diagnosis_branch_with_a_number_is_a_diagnosis_branch() -> None:
    assert is_diagnosis_branch("devorg/diagnosis-5159-tag-collision")
    assert not is_diagnosis_branch("devorg/diagnosis-cause-only")
    assert not is_diagnosis_branch("devorg/5159-a-diagnosis-branch")


_DIRTY = {"state": "dirty", "failed_checks": []}
_DIAGNOSIS = "devorg/diagnosis-5159-tag-collision"


class _Board(_RefusingRebaseGateway):
    """A GitHub stand-in: PR #5265 merged for issue #5159, diagnosis PR #5270 open and conflicted."""

    def __init__(self, closed: set[str]) -> None:
        super().__init__({"5270": dict(_DIRTY)}, refused={"5270"})
        self.closed_issues = closed
        self.read: list[str] = []
        self.comments: list[tuple[str, str]] = []
        self.updates: list[tuple[str, dict[str, object]]] = []
        self.labels: list[tuple[str, str]] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        self.read.append(external_id)
        return {
            "external_id": external_id,
            "state": "closed" if external_id in self.closed_issues else "open",
        }

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.updates.append((external_id, fields))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.append((external_id, label))

    def merged_pr_for_issue(self, *, issue: str) -> str | None:
        return "5265" if issue == "5159" else None


def _run(board: _Board, tmp_path: Path) -> list[str]:
    """One merge pass over diagnosis PR #5270, wired as the loop wires it; the events it wrote."""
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
    service.run_once([_pr(number="5270", branch=_DIAGNOSIS, head_sha="d1")])
    return events


def test_the_watch_reads_the_issue_a_diagnosis_branch_names(tmp_path: Path) -> None:
    board = _Board(closed=set())

    _run(board, tmp_path)

    assert "5159" in board.read
    assert "diagnosis" not in board.read


def test_a_conflicted_diagnosis_pr_of_a_delivered_issue_is_closed_as_a_duplicate(tmp_path: Path) -> None:
    board = _Board(closed=set())

    events = _run(board, tmp_path)

    assert DUPLICATE_EVENT in events
    assert board.updates == [("5270", {"state": "closed"})]
    [(pr, body)] = board.comments
    assert pr == "5270"
    assert "PR #5265" in body
    assert board.labels == []  # never handed to a person


def test_a_diagnosis_pr_of_a_closed_issue_is_closed_naming_the_merged_pr(tmp_path: Path) -> None:
    board = _Board(closed={"5159"})

    events = _run(board, tmp_path)

    assert "merge.superseded_closed" in events
    [(pr, body)] = board.comments
    assert pr == "5270"
    assert "PR #5265" in body
    assert board.labels == []


def test_a_conflicted_diagnosis_pr_nobody_delivered_still_waits_for_a_person(tmp_path: Path) -> None:
    board = _Board(closed=set())
    board.merged_pr_for_issue = lambda **_found: None  # type: ignore[method-assign]

    events = _run(board, tmp_path)

    assert DUPLICATE_EVENT not in events
    assert board.updates == []
