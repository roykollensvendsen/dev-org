"""A draft on a closed issue is closed on the next merge pass (issue #830).

On 12 December PR #586 on issue #462 sat open after the work merged through
another branch. A draft whose issue is closed is a dead hold, not partial work:
the merge pass tags its head, closes it and deletes its branch whatever its age
(issue #4930).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.merge.drafts.dead_draft import drop_dead_drafts
from dev_org.core.merge.steps.merge import MergePolicy, MergeService, PullRequest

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

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        del head_sha
        self.calls.append(("release", pr, branch, issue))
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
    """Closed under a tag with its branch on the next pass, whatever its age."""
    gateway = _BoardGateway(closed={"462"})
    service = _service(gateway)

    service.run_once([_draft("586", "devorg/462-merge-own-prs")])

    assert gateway.calls == [("release", "586", "devorg/462-merge-own-prs", "462")]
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
        def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
            del pr, branch, head_sha, issue
            refusal = "403"
            raise RuntimeError(refusal)

    events: list[str] = []
    drafts = [_draft("586", "devorg/462-merge-own-prs")]

    kept = drop_dead_drafts(_Refusing({"462"}), drafts, _journal(events))

    assert kept == drafts
    assert events == ["merge.dead_draft_failed"]


class _MergeAwareGateway(_BoardGateway):
    """A gateway that also answers which merged PR, if any, delivered an issue."""

    def __init__(self, closed: set[str], merged: dict[str, str] | None = None) -> None:
        super().__init__(closed)
        self.merged = merged or {}

    def merged_pr_for_issue(self, *, issue: str) -> str | None:
        return self.merged.get(issue)

    def close_pr(self, *, pr: str, comment: str) -> None:
        del comment
        self.calls.append(("close_untagged", pr))


def _ready(number: str, branch: str) -> PullRequest:
    """An own ready pull request with a head commit."""
    return PullRequest(
        number=number, branch=branch, author="dev-org-app[bot]", draft=False, head_sha="abc123"
    )


def test_a_ready_pr_whose_issue_closed_unmerged_is_tagged_closed_and_its_branch_deleted() -> None:
    """GIT-R33: the next look tags the head, closes the PR and deletes its branch."""
    gateway = _MergeAwareGateway(closed={"6369"})

    _service(gateway).run_once([_ready("6400", "devorg/6369-ready-work")])

    assert gateway.calls == [("release", "6400", "devorg/6369-ready-work", "6369")]


def test_a_ready_pr_whose_tag_is_not_read_back_stays_open_for_the_next_look() -> None:
    """A refused tag read-back leaves the PR open, and no later step closes it untagged."""

    class _Unconfirmed(_MergeAwareGateway):
        def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
            self.calls.append(("release", pr, branch, issue))
            refusal = f"tag not read back at {head_sha}"
            raise RuntimeError(refusal)

    gateway = _Unconfirmed(closed={"6369"})
    service = _service(gateway)
    events: list[str] = []
    ready = [_ready("6400", "devorg/6369-ready-work")]

    kept = drop_dead_drafts(gateway, ready, _journal(events))
    service.run_once(ready)
    service.run_once(ready)

    assert kept == []
    assert events == ["merge.dead_draft_failed"]
    assert gateway.calls == [("release", "6400", "devorg/6369-ready-work", "6369")] * 3


def test_a_persons_ready_pr_and_one_whose_issue_a_merge_closed_are_left_alone() -> None:
    """A person's branch is never dev-org's, and a merged issue is not closed unmerged."""
    gateway = _MergeAwareGateway(closed={"6369", "6370"}, merged={"6370": "6390"})
    events: list[str] = []
    prs = [_ready("6401", "fix/6369-by-hand"), _ready("6402", "devorg/6370-merged-elsewhere")]

    kept = drop_dead_drafts(gateway, prs, _journal(events))

    assert kept == prs
    assert gateway.calls == []
    assert events == []
