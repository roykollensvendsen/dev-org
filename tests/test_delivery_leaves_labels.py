"""A whole delivery leaves the owner's labels, milestones and epics alone (BOARD-R38, issue #5739).

``test_board_never_does.py`` proves the rule for one look of the loop, and
``test_delivery_board_writes.py`` judges the calls a delivery sends to a made-up
GitHub. Here the board is a folder (GEN-R44): one file per issue, which the
delivery reads and writes through its gateway. One scripted delivery runs from
pick to pull request through the runner's own ``deliver`` on a real git copy,
and the folder is compared before and after: every ``type:``, ``prio:`` and
``area:`` label and every milestone stands, no issue file is gone, and the epic
is unchanged outside its progress block.
"""

from __future__ import annotations

import json
import re
import subprocess
from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.adapters.agents.scripted_engine import ScriptedEngine
from dev_org.adapters.gateway.board_dir import WRITES_FILENAME, BoardDirAdapter
from dev_org.core.delivery.checks import checks_handback
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_draft_closes_after_three import _Gateway, _repo
from dev_org.core.plan.spec.epic import END_MARKER, START_MARKER
from dev_org.model.board.lifecycle import OUTCOME_COMPLETE, AttemptOutcome, CriterionEvidence

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Mapping

#: The labels only the owner sets, by how they start.
OWNER_LABELS = ("type:", "prio:", "area:")

READY, EPIC, OTHER = "41", "40", "42"
MILESTONE = {"number": 1, "title": "Iteration 1"}

#: The board the delivery starts from: the ready slice, its epic and one more slice.
ISSUES: dict[str, dict[str, Any]] = {
    READY: {
        # The scripted engine commits with the issue's title, so the title is a commit subject.
        "title": "docs: Thank the customer on the receipt",
        "body": f"Part of epic #{EPIC}\n\n## Acceptance criteria\n\n- [ ] 1. The receipt says thanks.\n",
        "labels": ["type:delivery", "prio:1", "area:loop", "ready"],
    },
    EPIC: {
        "title": "Receipts",
        "body": f"The receipts epic.\n\n- [ ] #{READY}\n- [ ] #{OTHER}\n",
        "labels": ["type:epic", "prio:1", "area:loop"],
    },
    OTHER: {
        "title": "Print the receipt",
        "body": f"Part of epic #{EPIC}\n",
        "labels": ["type:delivery", "prio:2", "area:cli"],
    },
}


def _number(external_id: str) -> str:
    return external_id.removeprefix("GH-")


class _FolderGateway(_Gateway):
    """The gateway double whose issues live in the board folder: every issue read and write goes there."""

    def __init__(self, folder: pathlib.Path) -> None:
        super().__init__()
        self.folder = BoardDirAdapter(folder)

    def read_issue(self, external_id: str) -> dict[str, object]:
        issue = self.folder.read_issue(_number(external_id))
        return issue | {"external_id": external_id, "state": str(issue["state"]).lower()}

    def update_issue(self, external_id: str, fields: Mapping[str, object]) -> None:
        self.folder.update_issue(_number(external_id), fields)

    def _labels(self, external_id: str) -> list[str]:
        return [str(name) for name in cast("list[object]", self.read_issue(external_id)["labels"])]

    def add_issue_label(self, external_id: str, label: str) -> None:
        super().add_issue_label(external_id, label)
        self.update_issue(external_id, {"labels": [*self._labels(external_id), label]})

    def remove_issue_label(self, external_id: str, label: str) -> None:
        kept = [name for name in self._labels(external_id) if name != label]
        self.update_issue(external_id, {"labels": kept})

    def add_issue_comment(self, external_id: str, body: str) -> None:
        comments = cast("list[object]", self.read_issue(external_id)["comments"])
        self.update_issue(external_id, {"comments": [*comments, {"body": body}]})


def _git(folder: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True)


def _board(root: pathlib.Path) -> pathlib.Path:
    """The board folder, as ``gh issue view`` prints each issue."""
    folder = root / "board"
    (folder / "issues").mkdir(parents=True)
    for number, issue in ISSUES.items():
        stored = {**issue, "number": int(number), "labels": [{"name": name} for name in issue["labels"]]}
        stored |= {"milestone": MILESTONE, "state": "OPEN", "comments": []}
        (folder / "issues" / f"{number}.json").write_text(json.dumps(stored), encoding="utf-8")
    return folder


def _with_the_solution(work: pathlib.Path) -> pathlib.Path:
    """The working copy, with the scripted engine's change for the ready issue on its solution branch."""
    _git(work, "checkout", "-b", f"solutions/{READY}")
    (work / "docs" / "receipt.md").write_text("Thank you\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "docs: Thank the customer")
    _git(work, "checkout", "main")
    return work


def snapshot(folder: pathlib.Path) -> dict[str, dict[str, Any]]:
    """Every issue file in the board folder, by number."""
    return {path.stem: json.loads(path.read_text()) for path in sorted((folder / "issues").glob("*.json"))}


def _owners_marks(issue: Mapping[str, Any]) -> tuple[list[str], object]:
    """The labels only the owner sets, and the milestone."""
    names = sorted(label["name"] for label in issue.get("labels") or [])
    return [name for name in names if name.startswith(OWNER_LABELS)], issue.get("milestone")


def owner_changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
    """Each issue whose owner's labels or milestone changed, in words."""
    kept = sorted(set(before) & set(after))
    changed = [n for n in kept if _owners_marks(before[n]) != _owners_marks(after[n])]
    return [f"#{n}: {_owners_marks(before[n])} became {_owners_marks(after[n])}" for n in changed]


def _outside_the_block(body: str) -> str:
    """An epic's text without its progress block."""
    block = rf"{re.escape(START_MARKER)}.*?{re.escape(END_MARKER)}"
    return re.sub(block, "", body, flags=re.DOTALL).rstrip()


def _as_its_owner_sees_it(issue: Mapping[str, Any]) -> dict[str, Any]:
    """An epic with its text outside the progress block: what dev-org may never change."""
    return {**issue, "body": _outside_the_block(str(issue.get("body") or ""))}


def losses_and_epic_edits(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
    """Each issue that was deleted, and each epic that changed outside its progress block, in words."""
    gone = [f"#{n} was deleted" for n in sorted(set(before) - set(after))]
    epics = [n for n, issue in before.items() if "type:epic" in _owners_marks(issue)[0] and n in after]
    edited = [n for n in epics if _as_its_owner_sees_it(before[n]) != _as_its_owner_sees_it(after[n])]
    return gone + [f"epic #{n} was edited" for n in edited]


class _Delivery:
    """One scripted delivery of the ready issue against the board folder."""

    def __init__(self, root: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = root
        self.folder = _board(root)
        self.gateway = _FolderGateway(self.folder)
        self.work = _with_the_solution(_repo(root))
        self.patch = monkeypatch
        self.before = snapshot(self.folder)

    def run(self) -> dict[str, object]:
        """Run the runner's own ``deliver`` once, judged complete, to an open pull request."""
        judged = AttemptOutcome(OUTCOME_COMPLETE, (CriterionEvidence(1, "thanks", "Checked: passed."),))
        self.patch.setattr("dev_org.core.delivery.steps.delivery.attempt.attempt_outcome", lambda **_: judged)
        runner = DeliveryRunner(
            workspace=self.work,
            gateway=cast("Any", self.gateway),
            engine=cast("Any", ScriptedEngine()),
            engine_budget_s=60,
            verify_commands=("true",),
            worktrees_root=self.root / "trees",
            scratch_root=self.root / "scratch",
            event_sink=lambda _event: None,
        )
        runner.claims_root = self.root / "claims"
        return runner.deliver(external_id=f"GH-{READY}")

    def after(self) -> dict[str, dict[str, Any]]:
        """The board folder's issues now."""
        return snapshot(self.folder)


@pytest.fixture
def delivery(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> _Delivery:
    """The ready issue's delivery, not yet run; no attempt gets a second engine turn."""
    monkeypatch.setattr(checks_handback, "worth_a_turn", lambda **_: False)
    return _Delivery(tmp_path, monkeypatch)


def test_a_delivery_changes_no_owner_label_or_milestone(delivery: _Delivery) -> None:
    """AC1: one scripted delivery to a pull request leaves every type, prio and area label and milestone."""
    result = delivery.run()

    assert owner_changes(delivery.before, delivery.after()) == []
    # The delivery did reach its pull request, so it did not pass by doing nothing.
    assert result["draft"] is False
    assert delivery.gateway.prs
    # And it wrote to the folder, so its writes were seen: the actual files on the ready issue.
    assert "devorg:actual-files" in (delivery.folder / WRITES_FILENAME).read_text()


def test_a_delivery_deletes_no_issue_and_edits_no_epic(delivery: _Delivery) -> None:
    """AC2: the same delivery leaves every issue file in place and the epic as its owner wrote it."""
    delivery.run()

    assert losses_and_epic_edits(delivery.before, delivery.after()) == []
    assert delivery.gateway.prs


def test_a_forbidden_write_on_the_folder_is_named(delivery: _Delivery) -> None:
    """The checks are not blind: an engine that strips a label and a milestone, edits and deletes is named."""
    work = ScriptedEngine.deliver_issue

    def with_the_writes(self: ScriptedEngine, **given: Any) -> str:
        delivery.gateway.remove_issue_label(f"GH-{READY}", "prio:1")
        delivery.gateway.update_issue(f"GH-{READY}", {"milestone": None})
        delivery.gateway.update_issue(f"GH-{EPIC}", {"body": "New."})
        (delivery.folder / "issues" / f"{OTHER}.json").unlink()
        return work(self, **given)

    delivery.patch.setattr(ScriptedEngine, "deliver_issue", with_the_writes)
    delivery.run()

    after = delivery.after()
    was, became = (
        (["area:loop", "prio:1", "type:delivery"], MILESTONE),
        (["area:loop", "type:delivery"], None),
    )
    assert owner_changes(delivery.before, after) == [f"#{READY}: {was} became {became}"]
    assert losses_and_epic_edits(delivery.before, after) == [
        f"#{OTHER} was deleted",
        f"epic #{EPIC} was edited",
    ]
