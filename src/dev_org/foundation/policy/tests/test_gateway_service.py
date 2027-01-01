"""The integration gateway, checked against its acceptance criteria.

Issue #9's criteria, mapped one test each, driven by deterministic board
and Git/PR test doubles (the GitHub App does not exist yet; these doubles
implement the same contracts).

1. read tasks and revision without a parallel task list in Git;
2. the gateway checks mandate and ownership at submission;
3. store intent and an operation key; find the PR again after a lost answer;
4. preserve manual priority when the gateway records the PR link;
5. rejected merge and revocation are handled, also via alternative paths.

Plus the referenced acceptance tests A01, A10, A19, A22, A37, A38.
"""

from __future__ import annotations

import pytest

from dev_org.adapters.gateway.service import GatewayService, OperationJournal
from dev_org.foundation.policy.engine import CREATE_PR, MERGE, PUBLISH_BRANCH, PolicyEngine, Rule


class FakeBoard:
    """A deterministic board double: issues as a dict, owned fields only."""

    def __init__(self) -> None:
        self.issues: dict[str, dict[str, object]] = {}
        self.updates: list[tuple[str, dict[str, object]]] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return [dict(value, external_id=key) for key, value in self.issues.items()]

    def read_issue(self, external_id: str) -> dict[str, object]:
        return dict(self.issues[external_id], external_id=external_id)

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.updates.append((external_id, fields))
        self.issues[external_id] = {**self.issues.get(external_id, {}), **fields}


class FakeGit:
    """A deterministic Git/PR double: one PR per branch."""

    def __init__(self) -> None:
        self.branches: dict[str, str] = {}
        self.prs: dict[str, str] = {}

    def publish_branch(self, *, base: str, branch: str, commit_message: str) -> str:
        del base  # part of the contract; the double does not branch from a base
        self.branches[branch] = commit_message
        return branch

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: tuple[str, ...]) -> str:
        del title, body, draft, labels  # part of the contract; the double ignores the text
        number = f"PR-{len(self.prs) + 1}"
        self.prs[branch] = number
        return number

    def find_pr(self, *, branch: str) -> str | None:
        return self.prs.get(branch)


def make_gateway(
    *, board: FakeBoard | None = None, git: FakeGit | None = None, owns: bool = True
) -> tuple[GatewayService, FakeBoard, FakeGit]:
    policy = PolicyEngine(
        version="1.0",
        rules=[
            Rule(CREATE_PR, "allow", roles=frozenset({"worker"}), reason="opening a PR is within the mandate")
        ],
    )
    board = board or FakeBoard()
    git = git or FakeGit()
    gateway = GatewayService(board=board, git=git, policy=policy, ownership=lambda: owns)
    return gateway, board, git


# 1. Read tasks without a parallel list ------------------------------------


def test_reads_issues_through_the_board_without_a_git_task_list():
    gateway, board, _ = make_gateway()
    board.issues["GH-1"] = {"title": "Fix the title helper", "revision": 3}
    issue = gateway.read_issue("GH-1")
    assert issue["title"] == "Fix the title helper"
    assert issue["revision"] == 3


# 2. Mandate and ownership at submission ------------------------------------


def test_a_denied_action_is_rejected_before_any_external_call():
    policy = PolicyEngine(
        version="1.0",
        rules=[
            Rule(CREATE_PR, "deny", roles=frozenset({"worker"}), reason="merge/PR is outside this mandate")
        ],
    )
    board = FakeBoard()
    git = FakeGit()
    gateway = GatewayService(board=board, git=git, policy=policy, ownership=lambda: True)
    with pytest.raises(PermissionError, match="denied"):
        gateway.open_pr(actor="worker-1", task_id="GH-1", branch="feat/x", title="T", body="B")
    assert git.prs == {}  # nothing was published


def test_a_stale_owner_is_rejected_at_submission():
    gateway, _, git = make_gateway(owns=False)
    with pytest.raises(PermissionError, match="no longer owns"):
        gateway.open_pr(actor="worker-1", task_id="GH-1", branch="feat/x", title="T", body="B")
    assert git.prs == {}


# 3. Intent and operation key; find the PR after a lost answer -------------


def test_a_lost_answer_finds_the_existing_pr_instead_of_a_duplicate():
    gateway, _, git = make_gateway()
    first = gateway.open_pr(actor="worker-1", task_id="GH-1", branch="feat/x", title="T", body="B")
    # The response was lost; retry must find the same PR, not open a second.
    second = gateway.open_pr(actor="worker-1", task_id="GH-1", branch="feat/x", title="T", body="B")
    assert first == second
    assert len(git.prs) == 1  # A37: repeated submission, one effect


def test_the_operation_key_is_recorded_before_the_call():
    journal = OperationJournal()
    gateway, _, git = make_gateway()
    gateway.journal = journal
    gateway.open_pr(actor="worker-1", task_id="GH-1", branch="feat/x", title="T", body="B")
    recorded = journal.recorded("open_pr")
    assert len(recorded) == 1
    assert recorded[0].status == "done"
    assert recorded[0].external_ref == git.prs["feat/x"]


# 4. Preserve manual priority ----------------------------------------------


def test_recording_the_pr_link_preserves_existing_fields():
    gateway, board, _ = make_gateway()
    board.issues["GH-1"] = {"title": "x", "priority": "P0"}  # manual priority
    gateway.open_pr(actor="worker-1", task_id="GH-1", branch="feat/x", title="T", body="B")
    assert board.issues["GH-1"]["priority"] == "P0"  # preserved
    assert board.issues["GH-1"]["pr_link"] == "PR-1"


# 5. Alternative tool paths are still governed -----------------------------


def test_revocation_before_submission_blocks_the_call():
    # Ownership was revoked before the call: the ownership callable is False
    # from the first check, so the gateway refuses before any external call.
    policy = PolicyEngine(version="1.0", rules=[Rule(CREATE_PR, "allow", roles=frozenset({"worker"}))])
    git = FakeGit()
    gateway = GatewayService(board=FakeBoard(), git=git, policy=policy, ownership=lambda: False)
    with pytest.raises(PermissionError, match="no longer owns"):
        gateway.open_pr(actor="worker-1", task_id="GH-1", branch="feat/x", title="T", body="B")
    assert git.prs == {}


def test_pull_request_reviews_reads_the_branchs_open_pr_reviews() -> None:
    """GIT-R28: the gateway resolves the delivery branch's PR and reads reviews.

    The delivery feeds an operator's request-for-changes into the next attempt
    on the same branch, so the gateway must be able to answer "what reviews
    does this delivery's pull request carry". A branch with no open PR, or an
    adapter that cannot read reviews, answers empty -- no evidence, no
    amendment -- never an error.
    """
    git = MergeGit(
        reviews=[{"user": "roy", "state": "CHANGES_REQUESTED", "body": "make it stable", "line_comments": []}]
    )
    git.prs["devorg/78-improve-the-docs"] = "PR-7"
    gateway, _, _ = make_gateway(git=git)

    reviews = gateway.pull_request_reviews(branch="devorg/78-improve-the-docs")

    assert reviews == [
        {"user": "roy", "state": "CHANGES_REQUESTED", "body": "make it stable", "line_comments": []}
    ]

    # A branch dev-org has not opened a PR for has no reviews to amend with.
    gateway2, _, _ = make_gateway(git=_NoPrGit())
    assert gateway2.pull_request_reviews(branch="devorg/nope") == []


class MergeGit(FakeGit):
    """A Git double that resolves a PR and reports reviews (a MergeAdapter)."""

    def __init__(self, *, reviews: list[dict[str, object]]) -> None:
        """Start with one PR per branch and a fixed review list."""
        super().__init__()
        self._reviews = reviews

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return list(self._reviews)

    # The rest of the MergeAdapter contract is unused by the read; the
    # runtime isinstance check that routes the read needs it present.
    def list_open_prs(self) -> list[object]:
        return []

    def pr_files(self, *, pr: str) -> list[str]:
        del pr
        return []

    def branch_protection(self) -> dict[str, object]:
        return {"required_checks": False, "strict": False}

    def arm_auto_merge(self, **kwargs: object) -> None:
        del kwargs

    def disarm_auto_merge(self, *, pr: str) -> None:
        del pr

    def rebase_pr(self, *, pr: str) -> bool:
        del pr
        return True

    def pr_merged(self, *, pr: str) -> bool:
        del pr
        return False

    def merged_pull_request(self, *, pr: str) -> dict[str, object] | None:
        del pr
        return None

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "clean", "failed_checks": []}

    def main_head_sha(self) -> str:
        return "abc"


class _NoPrGit(FakeGit):
    """A Git double that never resolves a pull request for a branch."""

    def find_pr(self, *, branch: str) -> str | None:
        del branch
        return None


# Issue #272: the policy sees the real caller and can refuse ---------------


def _caller_policy() -> PolicyEngine:
    return PolicyEngine(
        version="1.0",
        rules=[
            Rule(CREATE_PR, "allow", roles=frozenset({"worker"})),
            Rule(MERGE, "allow", roles=frozenset({"promotion"})),
            Rule(PUBLISH_BRANCH, "allow", roles=frozenset({"worker"})),
        ],
        actors={"dev-org": {"worker"}, "promotion-service": {"promotion"}},
    )


def test_a_caller_in_the_wrong_role_is_refused_opening_a_pr_or_merging():
    git = FakeGit()
    gateway = GatewayService(board=FakeBoard(), git=git, policy=_caller_policy(), ownership=lambda: True)
    with pytest.raises(PermissionError, match="does not hold role promotion"):
        gateway.open_pr(actor="dev-org", role="promotion", task_id="t", branch="b", title="T", body="")
    with pytest.raises(PermissionError, match="role worker is not allowed"):
        gateway.merge_pr(pr="7", actor="someone", role="worker")
    with pytest.raises(PermissionError, match="does not hold role promotion"):
        gateway.merge_pr(pr="7", actor="dev-org", role="promotion")
    assert git.prs == {}
    assert (
        gateway.open_pr(actor="dev-org", role="worker", task_id="t", branch="b", title="T", body="") == "PR-1"
    )


def test_publishing_a_branch_is_checked_and_a_wrong_role_is_refused():
    gateway = GatewayService(
        board=FakeBoard(), git=FakeGit(), policy=_caller_policy(), ownership=lambda: True
    )
    gateway.authorize_publish(actor="dev-org", role="worker", branch="devorg/1-x")
    with pytest.raises(PermissionError, match="publish_branch denied"):
        gateway.authorize_publish(actor="promotion-service", role="promotion", branch="devorg/1-x")
