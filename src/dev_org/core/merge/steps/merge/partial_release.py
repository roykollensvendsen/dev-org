"""Release a stale partial draft so its issue can be picked again (epic #575).

A *partial draft* is a draft pull request dev-org opened but did not finish.
It is never armed, but it must not freeze its own issue either: once it has
shown no advancement for the stale bound, its work is tagged on origin, the
draft is closed, and the branch claim comes off the issue (t-GH-488, BH3).

This job has nothing to do with the merge gates, so it lives here (issue
#2079) as a mixin the merge service inherits, like ``ArmEvery``. The service
owns the gateway, the policy and the durable state; this mixin only decides
and performs the release, through the ``release_partial_pr`` contract.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from dev_org.core.merge.drafts import green_draft
from dev_org.core.merge.drafts.ready_on_ci_round import left_reason, unproven_waits
from dev_org.core.merge.steps.merge import orphaned
from dev_org.core.merge.steps.merge.model import MergeDecision
from dev_org.model.names.branches import issue_number_from_branch

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from dev_org.core.merge.steps.merge.model import MergePolicy, MergeState, PullRequest


class PartialRelease:
    """The release step of the merge service for a stale partial draft.

    The merge service supplies the state and the helpers declared below.
    """

    if TYPE_CHECKING:
        state: MergeState
        gateway: object
        policy: MergePolicy
        delivery_running: Callable[[str], bool] | None
        _now_fn: Callable[[], datetime]

        def _call_gateway(self, name: str, **kwargs: object) -> object: ...
        def _save(self) -> None: ...
        def _record(self, event_type: str, payload: dict[str, object], message: str) -> None: ...

    @property
    def _can_release_partial(self) -> bool:
        """Whether the gateway can preserve and release a partial delivery (BH3).

        The release of a partial PR is an external side effect (a tag, a closed
        draft, a removed branch claim), so it is possible only when the gateway
        exposes ``release_partial_pr``. A gateway without it cannot release, and
        the decision stays a skip rather than pretending to act (ADR-DEV-012).
        """
        return callable(getattr(self.gateway, "release_partial_pr", None))

    def _partial_release_decision(self, pr: PullRequest) -> MergeDecision:
        """Decide whether a draft or partial PR is released or just left alone.

        A draft or partial PR is never armed, but a *stale partial* must not
        freeze its own issue (t-GH-488 + t-GH-829): when it is a delivery
        dev-org opened, the gateway can release it, the work is genuinely
        partial, and it has shown no advancement for the stale bound, the
        decision is to tag its work on origin, close the draft PR, and take
        the branch claim off the issue, so the issue becomes eligible again
        and the next pick builds on the tagged work.

        A draft or partial that is still moving is never released: an own
        partial whose ``updated_at`` is inside the bound (its branch moved, or
        the issue was re-picked, or an un-draft happened) is left for its
        delivery, and a ready draft that is not partial is left for its own
        un-draft/merge flow, never taken by the backstop (GIT-R20). A PR this
        service already released in a prior pass is skipped so the release is
        idempotent across a restart. A person's draft (or one the gateway
        cannot release) is simply not mergeable and is skipped; the release is
        never dev-org's to take.
        """
        if pr.is_own and self._can_release_partial:
            if pr.number in self.state.released_drafts:
                return MergeDecision(
                    "skip",
                    "this partial draft was already released in an earlier pass",
                    pr.number,
                )
            if not pr.is_partial:
                return MergeDecision(
                    "skip",
                    "a ready draft waits for its own un-draft/merge flow and is never released",
                    pr.number,
                )
            waits = unproven_waits(pr.number)  # CI still judges it: never stale (issue #4675)
            if not waits and orphaned.is_orphaned(pr, self._now_fn(), self.delivery_running):
                return MergeDecision("release", orphaned.ORPHANED_REASON, pr.number)
            if waits or not self._is_stale_for_release(pr):
                return MergeDecision("skip", left_reason(pr.number), pr.number)  # red says so (#1493)
            return MergeDecision(
                "release",
                "a stale partial PR is never armed; its work is tagged and the issue released for a re-pick",
                pr.number,
            )
        return MergeDecision("skip", "a draft or partial PR is never armed", pr.number)

    def _is_stale_for_release(self, pr: PullRequest) -> bool:
        """Whether a partial draft has shown no advancement for the stale bound.

        "No advancement" is measured from the PR's last commit (issue #1640),
        which ``updated_at`` holds when the snapshot names it: a later label
        or comment never makes a draft look advanced. An unknown instant is
        never stale, so a live draft is never released on a guess.
        """
        bound = timedelta(seconds=self.policy.stale_draft_bound_s)
        return green_draft.is_stale(pr.updated_at, self._now_fn(), bound)

    def _perform_release(self, pr: PullRequest, decision: MergeDecision) -> MergeDecision:
        """Tag a partial PR's work on origin, close its draft, and release the issue.

        The promotion surface performs exactly one release per pass, using only
        the ``release_partial_pr`` contract. The tag name the gateway returns and
        the closure are recorded to the event sink and the service state, so the
        operator's report names the tag and the release (BL5, BH3). An issue
        number is read from the delivery branch, so the record points at the
        issue the released PR belonged to.
        """
        if not self._can_release_partial:
            return MergeDecision("skip", decision.reason, pr.number)
        issue = issue_number_from_branch(pr.branch)
        try:
            tag = self._call_gateway(
                "release_partial_pr",
                pr=pr.number,
                branch=pr.branch,
                head_sha=pr.head_sha,
                issue=issue,
            )
        except Exception as error:  # noqa: BLE001 - a failed release is recorded, the pass still ends
            message = f"partial PR #{pr.number} could not be released: {error}"
            self.state.last_action = message
            self._record("merge.release_failed", {"pr": pr.number}, message)
            return MergeDecision("skip", message, pr.number)
        tag_name = str(tag or "")
        self.state.released_drafts[pr.number] = tag_name or "released"
        self._save()
        message = (
            f"released stale partial PR #{pr.number} for issue #{issue}: work tagged as "
            f"{tag_name or '<no tag>'} and the draft closed; the issue is eligible again"
        )
        self.state.last_action = message
        self._record(
            "merge.released",
            {"pr": pr.number, "branch": pr.branch, "issue": issue, "tag": tag_name},
            message,
        )
        return MergeDecision("release", message, pr.number)
