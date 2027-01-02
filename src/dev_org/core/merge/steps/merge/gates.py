"""The merge gates: decide whether one pull request may be armed.

The merge service runs these checks on every open pull request in a pass.
They only decide; they never act. The checks are grouped by what they ask:
whether the service and the PR are in a state to merge at all, whether dev-org
owns the PR and may touch its class, and whether its reviews are enough
(module map slice M2, issue #2185).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.merge.gate.stale_review import STALE_REASON
from dev_org.core.merge.steps.merge.model import (
    HELD_BY_HAND,
    HELD_FOR_LIKENESS,
    RISK_ORDER,
    MergeDecision,
    _coerce_pr,
)
from dev_org.core.merge.steps.merge.protected_approval import (
    APPROVAL_KEPT,
    WAITS_FOR_OPERATOR,
    approval_outcome,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from dev_org.core.merge.steps.merge.model import MergePolicy, MergeState, PullRequest

#: The skip reason of a pull request dev-org's own record did not open (GIT-R22, issue #5776).
NOT_OPENED_BY_DEVORG = "not opened by dev-org"


class Gates:
    """The gate checks of the merge service; the service supplies the state below."""

    if TYPE_CHECKING:
        state: MergeState
        policy: MergePolicy

        def _partial_release_decision(self, pr: PullRequest) -> MergeDecision: ...

    def evaluate(self, raw: PullRequest | Mapping[str, object]) -> MergeDecision:
        """Decide one PR against every gate; never performs an action."""
        pr = _coerce_pr(raw)
        for gate in (self._gate_state, self._gate_owner, self._gate_change_request, self._gate_reviews):
            decision = gate(pr)
            if decision is not None:
                return decision
        reason = f"risk {pr.risk}, required reviews satisfied, no blocking review finding"
        kept = self._protected_outcome(pr)
        return MergeDecision("arm", f"{reason}; {kept}" if kept else reason, pr.number)

    def _gate_state(self, pr: PullRequest) -> MergeDecision | None:
        """Whether the service is on and the PR is still waiting to be armed."""
        if not self.state.enabled:
            return MergeDecision("disabled", "automatic merging is switched off", pr.number)
        if pr.merged:
            return MergeDecision("skip", "the PR is already merged", pr.number)
        if pr.auto_merge_armed:
            return MergeDecision("wait", "auto-merge is already armed", pr.number)
        # A draft or partial PR is never armed, but it must not freeze its own
        # issue either (t-GH-488, BH3). Whether it is released (tag + close) or
        # merely skipped is decided in one helper so the release policy has one home.
        if pr.draft or pr.is_partial:
            return self._partial_release_decision(pr)
        # GIT-R29: the operator holds a green PR back with the needs:human label; dev-org never
        # takes it off. A PR held only for the likeness check says so instead (issue #1341).
        if pr.is_held:
            return MergeDecision("skip", HELD_FOR_LIKENESS if pr.likeness_wait else HELD_BY_HAND, pr.number)
        return None

    def _gate_owner(self, pr: PullRequest) -> MergeDecision | None:
        """Whether dev-org opened the PR, may merge its class, and is not its author."""
        # GIT-R22, DEL-R10: dev-org merges only a PR its own record opened. A
        # delivery runs on a devorg- branch; a PR on any other branch is a
        # person's and must never be merged under dev-org's identity.
        if not pr.is_own:
            return MergeDecision("skip", NOT_OPENED_BY_DEVORG, pr.number)
        # DEL-R22: a change that touches a protected class waits for the
        # operator. It is never armed automatically; only the operator's
        # ``dev-org approve`` (or a merge by hand) releases it (t-GH-462). The
        # operator may grant a class autonomous merging through
        # DEV_ORG_AUTONOMOUS_MERGE (2026-12-12); a protected PR without a class
        # name falls back to the generic ``protected`` class.
        # The approval holds for the protected changes seen: a rebase that moves none keeps it (issue #5976).
        outcome = self._protected_outcome(pr)
        if outcome is not None and outcome != APPROVAL_KEPT:
            return MergeDecision("skip", outcome, pr.number)
        # Required checks must be configured on main, so a red pull request
        # is never merged. The "up to date with main" rule is not required:
        # the owner turned it off on 14.12; the tests on main catch a
        # combination that breaks.
        if self.policy.require_branch_protection and not pr.required_checks:
            return MergeDecision(
                "skip", "required checks are not configured as branch protection on main", pr.number
            )
        if pr.risk not in RISK_ORDER:
            return MergeDecision("skip", f"unknown risk class {pr.risk!r}", pr.number)
        if self.policy.merge_identity in {pr.author, pr.implementer}:
            return MergeDecision("skip", "the merge identity may not merge a PR it implemented", pr.number)
        return None

    def _protected_outcome(self, pr: PullRequest) -> str | None:
        """Why a protected PR waits, or :data:`APPROVAL_KEPT`; None when it needs no approval."""
        if not pr.protected or (pr.protected_class or "protected") in self.policy.autonomous_classes:
            return None
        return approval_outcome(self.state.protected_approvals, pr) or WAITS_FOR_OPERATOR

    def _gate_change_request(self, pr: PullRequest) -> MergeDecision | None:
        """GIT-R28: the operator's change request holds even a green PR until a push answers it."""
        return MergeDecision("skip", pr.change_request, pr.number) if pr.change_request else None

    def _gate_reviews(self, pr: PullRequest) -> MergeDecision | None:
        """Whether the PR has the reviews and approvals its risk class needs."""
        required = max(
            self.policy.required_reviews_for(pr.risk),
            pr.required_reviews,
            1 if pr.review_required else 0,
        )
        review_present = pr.review_present or pr.approvals > 0 or pr.blocking_findings > 0
        if required and not review_present:
            reason = f"risk class {pr.risk} requires {required} review(s), and no review exists"
            return MergeDecision("skip", reason, pr.number, needs_review=True)
        if pr.approvals < required:
            reason = f"risk class {pr.risk} requires {required} approval(s), has {pr.approvals}"
            # A review that asks for changes goes back to the engine, so the owner is not asked.
            return MergeDecision("skip", reason, pr.number, needs_review=not pr.blocking_findings)
        if review_present and pr.blocking_findings:
            reason = f"review has {pr.blocking_findings} blocking finding(s)"
            return MergeDecision("skip", STALE_REASON if pr.review_stale else reason, pr.number)
        return None
