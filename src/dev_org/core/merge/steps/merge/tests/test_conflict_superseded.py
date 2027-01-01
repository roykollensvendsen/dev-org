"""A conflicted PR whose change main already carries is closed, not handed to a person (issue #5074).

On 27 December PRs #4942, #5017 and #4879 waited with ``needs:human``,
yet each was a second delivery of work already merged under the same title.
These tests run the merge pass wired as the loop wires it, through the
gateway service, and show such a PR is closed with a comment naming the commit
on main, its branch kept and ``pr.superseded`` written, while a PR whose
change is truly missing still goes to the owner with a note saying so. The
last tests pin how the GitHub adapter answers the question.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github.already_on_main import GitHubAlreadyOnMainMixin
from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.merge.steps.merge import MergeService, MergeState, MergeStateStore, make_merge_policy
from dev_org.core.merge.steps.merge.conflict_on_main import MISSING
from dev_org.core.merge.steps.merge.tests.test_merge_gates import _pr, _RefusingRebaseGateway

if TYPE_CHECKING:
    from pathlib import Path

_DIRTY = {"state": "dirty", "failed_checks": []}
_BRANCH = "devorg/diagnosis-4940-second-delivery"


class _Board(_RefusingRebaseGateway):
    """A GitHub stand-in: PR #4942 conflicts, no step takes it, and main may already carry it."""

    def __init__(self, on_main: dict[str, str]) -> None:
        super().__init__({"4942": dict(_DIRTY)}, refused={"4942"})
        self.on_main = on_main
        self.comments: list[tuple[str, str]] = []
        self.updates: list[tuple[str, dict[str, object]]] = []
        self.labelled: list[tuple[str, str]] = []
        self.deleted: list[str] = []

    def resolve_conflict(self, *, pr: str) -> bool:
        del pr
        return False

    def return_to_engine(self, *, pr: str, hunks: tuple[str, ...]) -> bool:
        del pr, hunks
        return False

    def change_on_main(self, *, pr: str, title: str) -> dict[str, str]:
        del pr, title
        return self.on_main

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.updates.append((external_id, fields))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labelled.append((external_id, label))

    def delete_remote_branch(self, branch: str) -> None:
        self.deleted.append(branch)


def _run(board: _Board, tmp_path: Path) -> list[tuple[str, dict[str, object]]]:
    """One merge pass wired as the loop wires it; the events it wrote."""
    events: list[tuple[str, dict[str, object]]] = []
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
        gateway=gateway, store=store, on_event=lambda kind, data: events.append((kind, data))
    )
    service.run_once([_pr(number="4942", branch=_BRANCH, title="fix: one step", head_sha="a1")])
    return events


def test_a_conflicted_pr_whose_subject_merged_is_closed_as_superseded(tmp_path: Path) -> None:
    board = _Board({"commit": "4ea414749", "check": "a commit on main has the same subject"})

    events = _run(board, tmp_path)

    superseded = [data for kind, data in events if kind == "pr.superseded"]
    assert superseded == [
        {
            "pr": "4942",
            "commit": "4ea414749",
            "check": "a commit on main has the same subject",
            "branch": _BRANCH,
        }
    ]
    assert board.updates == [("4942", {"state": "closed"})]
    [(pr, body)] = board.comments
    assert pr == "4942"
    assert "4ea414749" in body
    assert board.labelled == []  # never handed to a person
    assert board.deleted == []  # the branch is kept


def test_a_conflicted_pr_whose_change_is_missing_still_goes_to_the_owner(tmp_path: Path) -> None:
    board = _Board({})

    events = _run(board, tmp_path)

    assert "pr.superseded" not in [kind for kind, _data in events]
    assert board.updates == []
    assert board.labelled == [("4942", "needs:human")]
    [(_pr_number, body)] = board.comments
    assert MISSING in body  # the note says which check found it missing


class _Api(GitHubAlreadyOnMainMixin):
    """The adapter's reads over a fixed main and one PR branch."""

    repo = "o/r"

    def __init__(self, subjects: list[str], head_files: dict[str, str]) -> None:
        self.subjects = subjects
        self.head_files = head_files

    def _api(self, method: str, path: str, *, body: object = None) -> dict[str, object]:
        del method, body
        if path.endswith("/pulls/7"):
            return {"head": {"sha": "head1"}}
        files = self.head_files if "/trees/head1" in path else {"src/a.py": "blobA"}
        return {"tree": [{"path": name, "sha": blob} for name, blob in files.items()]}

    def _api_list(self, method: str, path: str, *, body: object = None) -> list[dict[str, object]]:
        del method, body
        if path.endswith("/files?per_page=100"):
            return [{"filename": name} for name in self.head_files]
        return [{"sha": f"main{n}000000000", "commit": {"message": s}} for n, s in enumerate(self.subjects)]


def test_the_adapter_finds_a_commit_on_main_with_the_same_subject() -> None:
    api = _Api(["feat: other", "fix: One step (#4950)\n\nbody"], {"src/a.py": "blobB"})

    found = api.change_on_main(pr="7", title="fix: one step")

    assert found == {"commit": "main10000000", "check": "a commit on main has the same subject"}


def test_the_adapter_finds_a_branch_with_no_diff_against_main() -> None:
    api = _Api(["feat: other"], {"src/a.py": "blobA"})

    found = api.change_on_main(pr="7", title="fix: one step")

    assert found == {"commit": "main00000000", "check": "its branch has no diff against main"}


def test_the_adapter_says_nothing_when_the_change_is_missing() -> None:
    api = _Api(["feat: other"], {"src/a.py": "blobB"})

    assert api.change_on_main(pr="7", title="fix: one step") == {}
