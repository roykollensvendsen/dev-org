"""A free lane reviews one open pull request or one ready issue (issue #1444)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.board.issues.board_review import OpenPullRequest, review_free_lane
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.model.backlog.backlog_groom import GroomNeed

Events = list[tuple[str, dict[str, object]]]

GOOD_BODY = """## Why
Because.

## Acceptance criteria
- [ ] 1. It works.

## Expected files
- a.py

## Depends on
- none
"""


class FakeGitHub:
    """A fake GitHub client: open pull requests, issues, and what was written back."""

    def __init__(self, prs: list[OpenPullRequest], issues: list[BoardIssue]) -> None:
        self.prs = prs
        self.issues = issues
        self.bodies: dict[str, str] = {}
        self.proposals: list[GroomNeed] = []

    def rebuild(self, pr: OpenPullRequest, findings: Sequence[str]) -> str:
        body = f"rebuilt from {pr.branch}: {len(findings)} findings"
        self.bodies[pr.number] = body
        return body

    def propose(self, need: GroomNeed) -> bool:
        self.proposals.append(need)
        return True


def _check(body: str) -> list[str]:
    return ["no Made by: line"] if "Made by:" not in body else []


def _run(github: FakeGitHub, *, lane_free: bool = True) -> tuple[str | None, Events]:
    events: Events = []
    item = review_free_lane(
        github.prs,
        github.issues,
        check_body=_check,
        rebuild=github.rebuild,
        propose=github.propose,
        emit=lambda name, payload: events.append((name, payload)),
        lane_free=lane_free,
    )
    return item, events


def test_a_free_lane_rebuilds_one_stale_pull_request_body() -> None:
    github = FakeGitHub(
        [
            OpenPullRequest("10", "fine", "b10", "- Made by: claude"),
            OpenPullRequest("11", "stale", "b11", "- Made by: claude\nThe engine left no report."),
            OpenPullRequest("12", "broken", "b12", "no line"),
        ],
        [BoardIssue("5", "x" * 80, frozenset({"ready"}), body="")],
    )
    item, events = _run(github)
    assert item == "PR #11"
    assert list(github.bodies) == ["11"]
    assert not github.proposals
    rebuilt = dict(events)["pr_body.rebuilt"]
    assert rebuilt["pr"] == "11"
    assert any("fallback sentence" in str(f) for f in rebuilt["findings"])  # type: ignore[attr-defined]


def test_a_failing_check_is_a_finding() -> None:
    github = FakeGitHub([OpenPullRequest("12", "broken", "b12", "no line")], [])
    item, events = _run(github)
    assert item == "PR #12"
    assert dict(events)["pr_body.rebuilt"]["findings"] == ["no Made by: line"]


def test_a_ready_issue_gets_a_groom_proposal_when_no_pull_request_needs_one() -> None:
    issue = BoardIssue("7", "y" * 70, frozenset({"ready"}), body="## Acceptance criteria\n- [ ] 1. a\n")
    fine = BoardIssue("3", "fine", frozenset({"ready"}), body=GOOD_BODY)
    unready = BoardIssue("2", "z" * 90, frozenset(), body="")
    github = FakeGitHub([OpenPullRequest("10", "fine", "b10", "- Made by: claude")], [unready, fine, issue])
    item, _ = _run(github)
    assert item == "issue #7"
    assert [need.issue.external_id for need in github.proposals] == ["7"]
    need = github.proposals[0]
    assert need.kind == "groom"
    assert need.sections == ("Why", "Expected files", "Depends on")
    assert any("title has 70 characters" in f for f in need.findings)


def test_each_review_writes_board_reviewed() -> None:
    github = FakeGitHub([OpenPullRequest("12", "broken", "b12", "no line")], [])
    _, events = _run(github)
    reviewed = dict(events)["board.reviewed"]
    assert reviewed == {
        "item": "PR #12",
        "findings": ["no Made by: line"],
        "changed": "the body was rebuilt from its branch",
    }
    issue = BoardIssue("7", "t", frozenset({"ready"}), body="")
    _, events = _run(FakeGitHub([], [issue]))
    assert dict(events)["board.reviewed"]["changed"] == "a devorg:groom proposal was posted"


def test_nothing_happens_without_a_free_lane_or_a_finding() -> None:
    github = FakeGitHub([OpenPullRequest("12", "broken", "b12", "no line")], [])
    assert _run(github, lane_free=False) == (None, [])
    clean = FakeGitHub([], [BoardIssue("3", "fine", frozenset({"ready"}), body=GOOD_BODY)])
    assert _run(clean) == (None, [])


def test_a_person_or_epic_issue_is_left_alone() -> None:
    issues = [
        BoardIssue("8", "t", frozenset({"ready", "needs:human"}), body=""),
        BoardIssue("9", "t", frozenset({"ready", "type:epic"}), body=""),
    ]
    assert _run(FakeGitHub([], issues)) == (None, [])
