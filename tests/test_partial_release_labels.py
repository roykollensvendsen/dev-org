"""An issue released as partial leaves the queue for a split (issue #1274).

Issue #274 was delivered nine times in one night, failing the same criterion
each time: the release closed the draft and tagged the work, but the issue kept
``ready`` and no ``needs:split``, so the loop picked it again. These tests use
a fake GitHub that keeps an issue's labels and comments, and pin the three
halves: the release relabels the issue and names the unmet criteria and the
tag; the next loop run leaves the issue alone; and the idle-lane split
proposal carries the tag into every slice.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
from typing import TYPE_CHECKING

import pytest
from tests.test_board_loop import issue as slice_issue

from dev_org.adapters.agents.groom_proposer import GroomProposer
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    BudgetReachedEngine,
    FakeBoard,
    ReleasingFakeGit,
    ReleasingGateway,
)
from dev_org.core.plan.slices.split.proposal import parse_proposal_comment
from dev_org.model.backlog.backlog_groom import GroomNeed, groom_needs
from dev_org.model.board.lifecycle import OUTCOME_FAILED, AttemptOutcome, CriterionEvidence
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL, READY_LABEL
from dev_org.model.slices import released_split
from dev_org.service.loop.loop_wiring.groom_split import SPLIT_STEPS

if TYPE_CHECKING:
    import pathlib

    from dev_org.model.board.board import BoardIssue


class FakeGitHub:
    """The issue side of GitHub: labels and comments per issue."""

    def __init__(self, labels: dict[str, set[str]] | None = None) -> None:
        """Start with the given labels and no comments."""
        self.labels: dict[str, set[str]] = labels or {}
        self.comments: dict[str, list[str]] = {}

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label."""
        self.labels.setdefault(external_id, set()).add(label)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Take one label off; one it never had is already off."""
        self.labels.setdefault(external_id, set()).discard(label)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment."""
        self.comments.setdefault(external_id, []).append(body)

    def issue_comments(self, external_id: str) -> list[str]:
        """The issue's comments, oldest first."""
        return list(self.comments.get(external_id, []))


class GitHubReleasingGateway(ReleasingGateway):
    """The delivery gateway double, with the fake GitHub's issue operations."""

    def __init__(self, github: FakeGitHub) -> None:
        """Bind the releasing double to the fake GitHub."""
        super().__init__(board=FakeBoard(title="Scan for keys"), git=ReleasingFakeGit())
        self.github = github

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Route to the fake GitHub."""
        self.github.add_issue_label(external_id, label)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Route to the fake GitHub."""
        self.github.remove_issue_label(external_id, label)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Route to the fake GitHub."""
        self.github.add_issue_comment(external_id, body)


def _outcome() -> AttemptOutcome:
    """An attempt that met criterion 1 and missed criterion 2."""
    return AttemptOutcome(
        kind=OUTCOME_FAILED,
        evidence=(
            CriterionEvidence(1, "The scan runs in CI.", "Checked: tests/test_scan.py::test_runs"),
            CriterionEvidence(2, "The scan fails on a seeded fake key.", "Not checked: still green"),
        ),
    )


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main, as the runner needs."""
    for args in (
        ("init", "-b", "main"),
        ("config", "user.email", "test@dev-org.local"),
        ("config", "user.name", "dev-org test"),
    ):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "README.md").write_text("Root.\n")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)
    return tmp_path


def test_release_swaps_ready_for_needs_split_and_names_criteria_and_tag() -> None:
    """AC1: on release the issue loses ``ready``, gains ``needs:split`` and gets a comment."""
    github = FakeGitHub({"GH-274": {READY_LABEL, "type:delivery"}})
    events: list[dict[str, object]] = []

    done = released_split.mark(
        github, events.append, ("t-1", "a-1", "GH-274"), tag="partial/GH-274/t9", outcome=_outcome()
    )

    assert done is True
    assert github.labels["GH-274"] == {NEEDS_SPLIT_LABEL, "type:delivery"}
    (comment,) = github.comments["GH-274"]
    assert "`partial/GH-274/t9`" in comment
    assert "2. The scan fails on a seeded fake key." in comment
    assert "The scan runs in CI." not in comment
    assert released_split.saved_tag([comment]) == "partial/GH-274/t9"
    assert events[-1]["event_type"] == "delivery.release_split_marked"


def test_nothing_released_changes_nothing_and_a_failed_write_is_journaled() -> None:
    """No tag means no release, and a failing GitHub never fails the delivery."""
    github = FakeGitHub({"GH-274": {READY_LABEL}})
    events: list[dict[str, object]] = []
    assert not released_split.mark(github, events.append, ("t", "a", "GH-274"), tag="", outcome=_outcome())
    assert github.labels["GH-274"] == {READY_LABEL}

    class Broken(FakeGitHub):
        def remove_issue_label(self, external_id: str, label: str) -> None:
            del external_id, label
            msg = "gh answered 502"
            raise RuntimeError(msg)

    assert not released_split.mark(Broken(), events.append, ("t", "a", "GH-274"), tag="x", outcome=_outcome())
    assert events[-1]["event_type"] == "delivery.release_split_failed"


def test_a_delivery_that_releases_its_draft_relabels_the_issue_on_fake_github(
    workspace: pathlib.Path,
) -> None:
    """AC3: a real runner delivery, released as partial, relabels and comments."""
    github = FakeGitHub({"GH-77": {READY_LABEL}})
    events: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=GitHubReleasingGateway(github),
        engine=BudgetReachedEngine(),
        engine_budget_s=30,
        event_sink=events.append,
    )

    runner.deliver(external_id="GH-77")

    released = [e for e in events if e.get("event_type") == "delivery.partial_released"]
    assert released
    tag = released[-1]["payload"]["tag"]  # type: ignore[index]
    assert READY_LABEL not in github.labels["GH-77"]
    assert NEEDS_SPLIT_LABEL in github.labels["GH-77"]
    assert any(f"`{tag}`" in comment for comment in github.comments["GH-77"])


def test_a_released_issue_is_not_picked_by_the_next_loop_run() -> None:
    """AC3: the loop's next run reads the fake GitHub and starts nothing."""
    github = FakeGitHub({"274": {READY_LABEL, "type:delivery", "prio:2"}})
    started: list[str] = []
    events: list[tuple[str, dict[str, object]]] = []

    def fetch() -> list[BoardIssue]:
        return [dataclasses.replace(slice_issue("274"), labels=frozenset(github.labels["274"]))]

    def deliver(issue: BoardIssue) -> str:
        started.append(issue.external_id)
        released_split.mark(
            github, lambda _e: None, ("t", "a", "274"), tag="partial/274/t1", outcome=_outcome()
        )
        return "PR-1273 (partial)"

    loop = BoardLoop(fetch=fetch, deliver=deliver, on_event=lambda kind, data: events.append((kind, data)))

    assert loop.run(max_cycles=2, interval_s=0) == 1
    assert started == ["274"]
    assert [kind for kind, _ in events].count("loop.picked") == 1


#: Four criteria, so a split keeps two in each part (issue #2097).
BODY_FOUR_CRITERIA = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n"
    "- [ ] 1. One.\n- [ ] 2. Two.\n- [ ] 3. Three.\n- [ ] 4. Four.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)


def test_idle_lane_split_of_a_released_issue_carries_the_tag_into_every_slice() -> None:
    """AC2: grooming sees a split candidate, and each proposed slice names the tag."""
    github = FakeGitHub({"274": {NEEDS_SPLIT_LABEL, "type:delivery", "prio:2"}})
    released_split.mark(github, lambda _e: None, ("t", "a", "274"), tag="partial/274/t9", outcome=_outcome())
    body = BODY_FOUR_CRITERIA
    board_issue = dataclasses.replace(slice_issue("274", body=body), labels=frozenset(github.labels["274"]))

    needs = groom_needs([board_issue])
    assert needs == [GroomNeed(board_issue, "split")]

    answer = {
        "issue": 274,
        "reason": "Four criteria, two keep failing.",
        "parts": [
            {"part": 1, "criteria": [1, 2], "title": "Run the scan", "expected_files": ["a.py"]},
            {"part": 2, "criteria": [3, 4], "title": "Fail on a fake key", "why": "The hard one."},
        ],
    }
    assert GroomProposer(github, lambda _prompt: f"```json\n{json.dumps(answer)}\n```", split=SPLIT_STEPS)(
        needs[0]
    )

    proposal = parse_proposal_comment(github.comments["274"][-1])
    assert proposal is not None
    assert len(proposal.parts) == 2
    for part in proposal.parts:
        assert part.why is not None
        assert "`partial/274/t9`" in part.why
    assert proposal.parts[1].why is not None
    assert proposal.parts[1].why.startswith("The hard one.")
