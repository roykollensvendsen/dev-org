"""The proposal pair: one issue, one pull request, and the wait it earns.

src/dev_org/core/observe/report/report/proposals.py opens the one issue GEN-R9 names and the one
pull request that closes it, carrying the round's proposals. These tests
drive it against a stand-in surface: the pair opens once, a second call
opens nothing twice, the pull request closes the issue, and no call changes
the specification itself -- the protected class holds the merge until the
owner approves.
"""

from __future__ import annotations

import pytest

from dev_org.core.observe.report.report.proposals import (
    Proposal,
    ProposalError,
    ProposalSurface,
    open_proposal_pull_request,
    proposal_branch,
    proposal_issue_title,
)


class FakeSurface:
    """A stand-in board and git surface: issues by title, pull requests by branch."""

    def __init__(self) -> None:
        self.issues: list[dict[str, object]] = []
        self.prs: dict[str, str] = {}
        self.pr_bodies: dict[str, str] = {}
        self.pr_calls: dict[str, dict[str, object]] = {}
        self._next_issue = 100
        self._next_pr = 200

    def fetch_changes(self) -> list[dict[str, object]]:
        return list(self.issues)

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        self._next_issue += 1
        self.issues.append(
            {
                "external_id": str(self._next_issue),
                "title": title,
                "body": body,
                "labels": labels,
                "milestone": milestone,
            }
        )
        return str(self._next_issue)

    def find_pr(self, *, branch: str) -> str | None:
        return self.prs.get(branch)

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: tuple[str, ...]) -> str:
        self._next_pr += 1
        self.prs[branch] = str(self._next_pr)
        self.pr_bodies[branch] = body
        self.pr_calls[branch] = {"title": title, "draft": draft, "labels": labels}
        return str(self._next_pr)


def _proposals() -> tuple[Proposal, ...]:
    return (
        Proposal(text="Add an outside-in part: one page for each surface, with examples."),
        Proposal(text="Freeze a version as a number and a commit.", kind="rule"),
    )


def test_the_surface_contract_is_the_shape_the_tests_and_the_adapter_answer():
    assert isinstance(FakeSurface(), ProposalSurface)


def test_the_issue_title_is_the_one_gen_r9_names():
    assert proposal_issue_title("0.42", 1) == "Specification 0.42: proposals of iteration 1"


def test_the_branch_is_a_function_of_the_iteration_alone():
    assert proposal_branch(1) == "devorg-spec-proposals-iteration-1"
    assert proposal_branch(1) == proposal_branch(1)


def test_opening_carries_the_proposals_through_one_issue_and_one_pull_request():
    surface = FakeSurface()

    outcome = open_proposal_pull_request(surface, version="0.42", iteration=1, proposals=_proposals())

    assert outcome.status == "created"
    assert outcome.title == "Specification 0.42: proposals of iteration 1"
    assert len(surface.issues) == 1
    assert surface.issues[0]["title"] == outcome.title
    assert outcome.issue == "101"
    assert outcome.pr == "201"
    assert outcome.next_step == "dev-org approve 101"


def test_the_issue_body_carries_every_proposal():
    surface = FakeSurface()

    open_proposal_pull_request(surface, version="0.42", iteration=1, proposals=_proposals())

    body = str(surface.issues[0]["body"])
    assert "Add an outside-in part" in body
    assert "Freeze a version as a number and a commit." in body
    assert "never changes the specification by itself" in body


def test_the_pull_request_closes_the_issue_and_says_it_waits_for_the_owner():
    surface = FakeSurface()

    outcome = open_proposal_pull_request(surface, version="0.42", iteration=1, proposals=_proposals())

    body = surface.pr_bodies[proposal_branch(1)]
    assert f"Closes #{outcome.issue}" in body
    assert "protected class" in body
    assert "waits for the owner" in body


def test_a_second_call_opens_nothing_twice():
    surface = FakeSurface()

    first = open_proposal_pull_request(surface, version="0.42", iteration=1, proposals=_proposals())
    second = open_proposal_pull_request(surface, version="0.42", iteration=1, proposals=_proposals())

    assert first.status == "created"
    assert second.status == "already_open"
    assert second.issue == first.issue
    assert second.pr == first.pr
    assert len(surface.issues) == 1
    assert len(surface.prs) == 1


def test_a_pull_request_left_unopened_is_opened_on_the_retry():
    surface = FakeSurface()
    first = open_proposal_pull_request(surface, version="0.42", iteration=1, proposals=_proposals())
    # A crash between the issue and the pull request: the issue stands, the PR does not.
    del surface.prs[proposal_branch(1)]

    retry = open_proposal_pull_request(surface, version="0.42", iteration=1, proposals=_proposals())

    assert retry.status == "already_open"
    assert retry.issue == first.issue
    assert retry.pr is not None


def test_a_round_with_no_proposals_opens_nothing():
    surface = FakeSurface()

    with pytest.raises(ProposalError, match="at least one proposal"):
        open_proposal_pull_request(surface, version="0.42", iteration=1, proposals=())

    assert surface.issues == []


def test_a_version_is_named_every_time():
    surface = FakeSurface()

    with pytest.raises(ProposalError, match="version"):
        open_proposal_pull_request(surface, version="  ", iteration=1, proposals=_proposals())


def test_a_proposal_refuses_an_empty_text_or_an_unknown_kind():
    with pytest.raises(ProposalError, match="text"):
        Proposal(text="   ")
    with pytest.raises(ProposalError, match="changes one of"):
        Proposal(text="x", kind="vibes")


def test_a_proposal_renders_as_a_numbered_line():
    rendered = Proposal(text="Freeze a version.", detail="as a number and a commit").render(2)

    assert rendered.startswith("  2   Freeze a version.")
    assert "as a number and a commit" in rendered
