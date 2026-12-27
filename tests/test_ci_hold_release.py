"""The owner releases a CI-changing pull request for one head commit (issue #1602)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core import ci_hold, ci_hold_text
from dev_org.follow import needs

if TYPE_CHECKING:
    from pathlib import Path

WORKFLOW = ".github/workflows/checks.yml"


class FakeGitHub:
    """The reads and writes the hold makes, on one CI-changing pull request."""

    repo = "owner/dev-org"

    def __init__(self) -> None:
        self.labels: list[str] = []
        self.head = "aaa111"
        self.reviews: list[dict[str, object]] = []
        self.labelled: list[str] = []

    def snapshot(self) -> dict[str, object]:
        return {
            "number": 1529,
            "head_sha": self.head,
            "labels": [{"name": name} for name in self.labels],
            "changed_paths": [WORKFLOW],
        }

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labelled.append(external_id)
        self.labels.append(label)

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        return list(self.reviews) if pr == "1529" else []


def _pass(github: FakeGitHub, tmp_path: Path) -> dict[str, object]:
    return ci_hold.hold(github.snapshot(), github, memory=ci_hold.HoldMemory(tmp_path / "ci-hold.json"))


def test_removing_the_label_releases_that_commit_and_a_new_push_holds_again(tmp_path: Path) -> None:
    github = FakeGitHub()
    held = _pass(github, tmp_path)
    assert held["ci_hold"] is True
    assert github.labelled == ["1529"]

    github.labels.clear()  # the owner removes needs:human on GitHub
    released = _pass(github, tmp_path)
    assert released["ci_released"] == "aaa111"
    assert not released.get("needs_human")
    assert github.labelled == ["1529"]

    again = _pass(github, tmp_path)  # the next pass keeps the release
    assert again["ci_released"] == "aaa111"
    assert github.labelled == ["1529"]

    github.head = "bbb222"  # a new commit is pushed
    pushed = _pass(github, tmp_path)
    assert pushed["ci_hold"] is True
    assert pushed["needs_human"] is True
    assert github.labelled == ["1529", "1529"]


def test_a_label_the_pass_never_saw_on_this_commit_is_added(tmp_path: Path) -> None:
    github = FakeGitHub()
    _pass(github, tmp_path)
    github.labels.clear()
    github.head = "bbb222"  # pushed and label gone at once: not a release of the new commit
    assert _pass(github, tmp_path)["ci_hold"] is True


def test_an_approving_review_by_the_owner_on_the_head_releases_it(tmp_path: Path) -> None:
    github = FakeGitHub()
    github.labels = ["needs:human"]
    github.reviews = [{"user": "owner", "state": "APPROVED", "commit_id": "aaa111"}]
    released = _pass(github, tmp_path)
    assert released["ci_released"] == "aaa111"
    assert not released.get("needs_human")


def test_an_approval_by_someone_else_or_on_an_old_commit_does_not_release(tmp_path: Path) -> None:
    github = FakeGitHub()
    github.reviews = [
        {"user": "reviewer", "state": "APPROVED", "commit_id": "aaa111"},
        {"user": "owner", "state": "APPROVED", "commit_id": "old000"},
    ]
    assert _pass(github, tmp_path)["ci_hold"] is True


def test_the_reason_names_the_release(tmp_path: Path) -> None:
    github = FakeGitHub()
    _pass(github, tmp_path)
    github.labels.clear()
    released = _pass(github, tmp_path)
    text = ci_hold_text.waiting_text("nothing to merge", [released])
    assert "PR #1529 changes CI's workflow files; released by the owner at aaa111" in text
    assert ci_hold_text.WAITS_TEXT not in text


def test_dev_org_needs_does_not_list_a_released_pull_request(tmp_path: Path) -> None:
    github = FakeGitHub()
    _pass(github, tmp_path)
    github.labels.clear()
    _pass(github, tmp_path)
    assert "needs:human" not in github.labels
    pr = {**github.snapshot(), "title": "ci: run the checks"}
    assert needs.held_rows([pr], now=datetime.now(tz=UTC), project="owner/dev-org") == []


def test_the_hold_offers_none_of_the_wording() -> None:
    """The wording is reached through its own module only (issue #4939)."""
    for name in ci_hold_text.__all__:
        assert not hasattr(ci_hold, name)
        assert name not in ci_hold.__all__
