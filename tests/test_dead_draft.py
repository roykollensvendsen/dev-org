"""A draft on a closed issue is closed on the next merge pass (issue #830).

On 12 December PR #586 on issue #462 sat open after the work merged through
another branch. A draft whose issue is closed is a dead hold, not partial work:
the merge pass closes it and deletes its branch whatever its age, with no tag
and without making the issue pickable again.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.dead_draft import drop_dead_drafts
from dev_org.core.merge import MergePolicy, MergeService, PullRequest
from dev_org.gateway.service import GatewayService

if TYPE_CHECKING:
    from collections.abc import Callable

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


class _BoardGateway:
    """A merge gateway that knows which issues are closed and records every write."""

    def __init__(self, closed: set[str]) -> None:
        self.closed = closed
        self.calls: list[tuple[str, ...]] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return []

    def closed_issue_numbers(self, *, issues: list[str]) -> set[str]:
        return {issue for issue in issues if issue in self.closed}

    def close_dead_hold(self, *, pr: str, branch: str) -> None:
        self.calls.append(("close", pr, branch))

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        del branch, head_sha
        self.calls.append(("release", pr, issue))
        return f"partial/{issue}/tag"


def _draft(number: str, branch: str, *, updated_at: str = "2026-12-12T11:59:00Z") -> PullRequest:
    """A young own partial draft: one minute old, far inside the stale bound."""
    return PullRequest(
        number=number,
        branch=branch,
        author="dev-org-app[bot]",
        draft=True,
        partial=True,
        updated_at=updated_at,
    )


def _journal(events: list[str]) -> Callable[[str, dict[str, object], str], None]:
    def record(event: str, payload: dict[str, object], message: str) -> None:
        del payload, message
        events.append(event)

    return record


def _service(gateway: _BoardGateway) -> MergeService:
    return MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        now=lambda: NOW,
    )


def test_a_young_draft_on_a_closed_issue_is_closed_and_its_branch_deleted() -> None:
    """Criterion 1 and 2: closed with its branch on the next pass, no tag, no release."""
    gateway = _BoardGateway(closed={"462"})
    service = _service(gateway)

    service.run_once([_draft("586", "devorg/462-merge-own-prs")])

    assert gateway.calls == [("close", "586", "devorg/462-merge-own-prs")]
    # No partial tag and no release, so the issue is never made pickable again.
    assert not any(call[0] == "release" for call in gateway.calls)
    assert service.state.released_drafts == {}


def test_a_young_draft_on_an_open_issue_is_left_alone() -> None:
    """Out of scope: a draft on an open issue keeps the stale-draft rule."""
    gateway = _BoardGateway(closed=set())

    decision = _service(gateway).run_once([_draft("600", "devorg/600-open-work")])

    assert gateway.calls == []
    assert decision.action != "release"


def test_a_persons_draft_on_a_closed_issue_is_never_closed() -> None:
    """Only a branch dev-org made is dev-org's to close."""
    gateway = _BoardGateway(closed={"462"})

    _service(gateway).run_once([_draft("587", "fix/462-by-hand")])

    assert gateway.calls == []


def test_a_gateway_without_the_board_read_keeps_the_old_behaviour() -> None:
    """A gateway with no closed-issue read leaves every draft in the pass."""
    drafts = [_draft("586", "devorg/462-merge-own-prs")]
    events: list[str] = []

    kept = drop_dead_drafts(object(), drafts, _journal(events))

    assert kept == drafts
    assert events == []


def test_a_failed_close_is_recorded_and_the_draft_stays() -> None:
    """A close the board refuses never stops the rest of the pass."""

    class _Refusing(_BoardGateway):
        def close_dead_hold(self, *, pr: str, branch: str) -> None:
            del pr, branch
            refusal = "403"
            raise RuntimeError(refusal)

    events: list[str] = []
    drafts = [_draft("586", "devorg/462-merge-own-prs")]

    kept = drop_dead_drafts(_Refusing({"462"}), drafts, _journal(events))

    assert kept == drafts
    assert events == ["merge.dead_draft_failed"]


class _Board:
    """A board double: issue states, and the writes made to it."""

    def __init__(self) -> None:
        self.states = {"462": "closed", "600": "open"}
        self.updates: list[tuple[str, dict[str, object]]] = []
        self.deleted: list[str] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"state": self.states.get(external_id, "open")}

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.updates.append((external_id, fields))

    def delete_remote_branch(self, branch: str) -> None:
        self.deleted.append(branch)


def test_the_gateway_reads_closed_issues_and_closes_the_draft_with_its_branch() -> None:
    """The gateway closes the pull request and deletes the branch, writing no tag."""
    board = _Board()
    gateway = GatewayService(board=board, git=board, merge=board, policy=None)  # type: ignore[arg-type]

    assert gateway.closed_issue_numbers(issues=["462", "600"]) == {"462"}
    gateway.close_dead_hold(pr="586", branch="devorg/462-merge-own-prs")

    assert board.updates == [("586", {"state": "closed"})]
    assert board.deleted == ["devorg/462-merge-own-prs"]
