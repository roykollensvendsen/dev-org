"""The merge service: decide and arm automatic PR merges behind gates (t-GH-266).

The gates, the shadow mode and the one-command off switch are described in
the folder's own docstring (``dev_org.core.merge``). This module holds the
service that walks the open pull requests and arms each one that clears
them; the values it decides over live in ``model`` and the conflict repair
rule in ``conflicts``.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import cast

from dev_org.core.branches import issue_number_from_branch as _issue_number_from_branch
from dev_org.core.ci_rerun import rerun_setup_failure
from dev_org.core.dead_draft import drop_dead_drafts
from dev_org.core.merge.conflicts import (
    _CONFLICT_ACTIONS,
    ConflictResolutionGateway,
    _conflict_commands,
    _conflict_facts,
    classify_conflict,
)
from dev_org.core.merge.model import (
    HELD_BY_HAND,
    HELD_FOR_LIKENESS,
    RISK_ORDER,
    DecisionAction,
    MergeDecision,
    MergedPullRequest,
    MergeGateway,
    MergePolicy,
    MergeState,
    MergeStateStore,
    MergeStatus,
    PullRequest,
    _coerce_pr,
    default_merge_policy,
)
from dev_org.core.merge_pass import StallWatch, retry_superseded
from dev_org.core.merge_service import ArmEvery, no_candidate_reason
from dev_org.core.red_pr_sweep import left_reason
from dev_org.core.stale_review import STALE_REASON

_LOG = logging.getLogger(__name__)


class MergeService(ArmEvery):
    """Decide and arm automatic PR merges, every gated PR in one pass."""

    def __init__(  # noqa: PLR0913 - the gateway, policy, state, store, event sink, and shadow override
        self,
        *,
        gateway: MergeGateway,
        policy: MergePolicy | None = None,
        state: MergeState | None = None,
        store: MergeStateStore | None = None,
        on_event: Callable[[str, dict[str, object]], None] | None = None,
        shadow_rounds: int | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        """Bind the service to its gateway, policy, and durable state.

        ``state`` is used when given (tests); ``store`` persists it between
        runs. ``shadow_rounds`` overrides the state's shadow budget for this
        service, which is how a caller starts a measured shadow period.
        ``now`` is the clock the stale-draft bound measures against; it
        defaults to the wall clock and a test pins it to prove an output
        without waiting the bound out.
        """
        self.gateway = gateway
        self.policy = policy or default_merge_policy()
        if not self.policy.identity_is_separate():
            msg = (
                f"merge identity {self.policy.merge_identity!r} is also an implementer; "
                "the merge identity must be separate"
            )
            raise ValueError(msg)
        self.store = store
        self.state = state or (store.load() if store is not None else MergeState())
        if shadow_rounds is not None:
            self.state.shadow_rounds = max(0, int(shadow_rounds))
        self.on_event = on_event
        self._now_fn = now or (lambda: datetime.now(UTC))

    # -- the decision -------------------------------------------------------

    def evaluate(self, raw: PullRequest | Mapping[str, object]) -> MergeDecision:  # noqa: C901, PLR0911, PLR0912 - the gates are a flat checklist
        """Decide one PR against every gate; never performs an action."""
        pr = _coerce_pr(raw)
        if not self.state.enabled:
            return MergeDecision("disabled", "automatic merging is switched off", pr.number)
        if pr.merged:
            return MergeDecision("skip", "the PR is already merged", pr.number)
        if pr.auto_merge_armed:
            return MergeDecision("wait", "auto-merge is already armed", pr.number)
        # A draft or partial PR is never armed, but it must not freeze its own
        # issue either (t-GH-488, BH3). Whether it is released (tag + close) or
        # merely skipped is decided in one helper so this gate stays a flat
        # checklist and the release policy has one home.
        if pr.draft or pr.is_partial:
            return self._partial_release_decision(pr)
        # GIT-R29: the operator holds a green PR back with the needs:human label; dev-org never
        # takes it off. A PR held only for the likeness check says so instead (issue #1341).
        if pr.is_held:
            return MergeDecision("skip", HELD_FOR_LIKENESS if pr.likeness_wait else HELD_BY_HAND, pr.number)
        # GIT-R22: dev-org merges only a PR its own record opened. A delivery
        # runs on a devorg- branch; a PR on any other branch is a person's and
        # must never be merged under dev-org's identity.
        if not pr.is_own:
            return MergeDecision(
                "skip",
                "a PR on a branch dev-org did not open is never merged",
                pr.number,
            )
        # DEL-R22: a change that touches a protected class waits for the
        # operator. It is never armed automatically; only the operator's
        # ``dev-org approve`` (or a merge by hand) releases it. This is the
        # loop's own-protected rule (t-GH-462). The operator may grant a
        # class autonomous merging through DEV_ORG_AUTONOMOUS_MERGE, so the
        # first-generation dev-org can merge specification changes itself
        # and flip back to manual per class at will (2026-12-12); a
        # protected PR without a class name falls back to the generic
        # ``protected`` class, which is granted as ``protected``.
        if pr.protected:
            protected_class = pr.protected_class or "protected"
            if protected_class not in self.policy.autonomous_classes:
                return MergeDecision(
                    "skip",
                    "a PR that changes a protected class waits for the operator and is never armed",
                    pr.number,
                )
        # Required checks must be configured on main, so a red pull request
        # is never merged. The "up to date with main" rule is not required:
        # the owner turned it off on 14.12 so green pull requests merge one
        # after another without being rebased and tested again in turn. The
        # tests on main catch a combination that breaks.
        if self.policy.require_branch_protection and not pr.required_checks:
            return MergeDecision(
                "skip",
                "required checks are not configured as branch protection on main",
                pr.number,
            )
        if pr.risk not in RISK_ORDER:
            return MergeDecision("skip", f"unknown risk class {pr.risk!r}", pr.number)
        if self.policy.merge_identity in {pr.author, pr.implementer}:
            return MergeDecision(
                "skip",
                "the merge identity may not merge a PR it implemented",
                pr.number,
            )
        required = max(
            self.policy.required_reviews_for(pr.risk),
            pr.required_reviews,
            1 if pr.review_required else 0,
        )
        review_present = pr.review_present or pr.approvals > 0 or pr.blocking_findings > 0
        if required and not review_present:
            return MergeDecision(
                "skip",
                f"risk class {pr.risk} requires {required} review(s), and no review exists",
                pr.number,
            )
        if pr.approvals < required:
            return MergeDecision(
                "skip",
                f"risk class {pr.risk} requires {required} approval(s), has {pr.approvals}",
                pr.number,
            )
        if review_present and pr.blocking_findings:
            reason = f"review has {pr.blocking_findings} blocking finding(s)"
            return MergeDecision("skip", STALE_REASON if pr.review_stale else reason, pr.number)
        return MergeDecision(
            "arm",
            f"risk {pr.risk}, required reviews satisfied, no blocking review finding",
            pr.number,
        )

    # -- the merge pass ----------------------------------------------------

    def run_once(self, prs: Sequence[PullRequest | Mapping[str, object]] | None = None) -> MergeDecision:
        """Run one merge pass and return what it did.

        The pass is serialized across processes by the state lock. It arms
        every PR that clears the gates (issue #1376), and after a merge it
        rebases each candidate before arming it (issue 13).
        """
        if self.store is None:
            return self._run_once(prs)
        with self.store.lock():
            self.state = self.store.load()
            decision = self._run_once(prs)
            self.store.save(self.state)
            return decision

    def _run_once(self, prs: Sequence[PullRequest | Mapping[str, object]] | None) -> MergeDecision:
        """The serialized body of one pass."""
        if not self.state.enabled:
            return MergeDecision("disabled", "automatic merging is switched off")
        raw_prs = list(prs) if prs is not None else list(self._list_open_prs())
        open_prs = [_coerce_pr(raw) for raw in raw_prs]
        open_prs = drop_dead_drafts(self.gateway, [pr for pr in open_prs if not pr.merged], self._record)

        main_sha = self._main_sha(open_prs)
        merged_since = False

        # A PR armed by an earlier pass is in flight: it is tended, and while it
        # waits no release or repair runs, but the gated PRs behind it are armed.
        waiting, stuck, merged_since = self._tend_in_flight(open_prs)

        if main_sha and self.state.last_main_sha and main_sha != self.state.last_main_sha:
            merged_since = True

        decisions = [(pr, self.evaluate(pr)) for pr in open_prs]

        # A draft or partial delivery is not a merge candidate, but it must not
        # freeze its own issue: the release decision (BH3, BL5) tags the work on
        # origin, closes the draft PR, and removes the branch claim so the issue
        # is eligible again. A release is performed before any arming, and one
        # release per pass keeps promotion one action at a time.
        # A release that fails (a 403 on a tag whose commit changes a workflow,
        # 12.12) is recorded and passed over: it must never keep the next
        # release, or the arming below, from happening on every later pass.
        for pr, decision in decisions if waiting is None else ():
            if decision.action != "release":
                continue
            released = self._perform_release(pr, decision)
            if released.action == "release":
                return released

        # A conflicted own PR is not armed either, but it need not be left for a
        # person either (t-GH-868): the pass classifies each dirty PR's conflict
        # and, when a capable gateway can repair it, repairs one per pass before
        # any candidate is armed -- regenerating a conflict that is only in files
        # a script generates, or closing under a partial tag one that touches
        # code main removed. A repair that fails is recorded and passed over, so
        # it never holds the next repair or the arming below on every later pass.
        for pr, decision in decisions if waiting is None else ():
            repair = self._tend_conflict(pr, decision)
            if repair is not None and repair.action != "skip":
                return repair

        # Every PR that clears the gates is armed in this pass (issue #1376);
        # an armed PR still in flight no longer holds the ones behind it.
        return self._arm_every(decisions, (waiting, stuck, merged_since), main_sha)

    def _no_candidate(
        self,
        decisions: Sequence[tuple[PullRequest, MergeDecision]],
        stuck: set[str],
        passed_over: list[str],
        refused: Mapping[str, str],
    ) -> MergeDecision:
        """The pass's answer when no PR is left to arm: every PR it looked at, with why (issue #1604)."""
        if stuck and not passed_over and not refused:
            # This pass disarmed a stuck PR; say so rather than a gate reason.
            return MergeDecision("skip", self.state.last_action)
        reason = no_candidate_reason(decisions, passed_over, refused)
        self.state.last_action = f"no merge: {reason}"
        return MergeDecision("skip", reason)

    def _shadow_round(self, pr: PullRequest, decision: MergeDecision) -> MergeDecision:
        """Count one shadow round: say what would be merged, and merge nothing."""
        self.state.rounds_completed += 1
        message = (
            f"would merge PR #{pr.number} "
            f"(shadow round {self.state.rounds_completed}/{self.state.shadow_rounds}: "
            f"{decision.reason})"
        )
        self.state.last_action = message
        self._record("merge.would_merge", {"pr": pr.number, "reason": decision.reason}, message)
        return MergeDecision("would_arm", message, pr.number)

    # -- on/off -------------------------------------------------------------

    def disable(self, *, disarm: bool = True) -> list[str]:
        """Switch the service off and, by default, disarm live auto-merges.

        Returns the PRs that were disarmed. The state is saved so a restart
        cannot re-arm until the service is explicitly switched on.
        """
        self.state.enabled = False
        self.state.armed_pr = None
        disarmed: list[str] = []
        if disarm:
            for raw in self._list_open_prs():
                pr = _coerce_pr(raw)
                if pr.auto_merge_armed:
                    self._call_gateway("disarm_auto_merge", pr=pr.number)
                    disarmed.append(pr.number)
        self.state.last_action = "automatic merging switched off"
        self._save()
        self._record("merge.disabled", {"disarmed": disarmed}, "automatic merging switched off")
        return disarmed

    def enable(self, *, shadow_rounds: int | None = None) -> None:
        """Switch the service on; optionally start a fresh shadow budget."""
        self.state.enabled = True
        if shadow_rounds is not None:
            self.state.shadow_rounds = max(0, int(shadow_rounds))
            self.state.rounds_completed = 0
        self.state.last_action = "automatic merging switched on"
        self._save()
        self._record("merge.enabled", {}, "automatic merging switched on")

    # -- gateway helpers ----------------------------------------------------

    def _list_open_prs(self) -> Sequence[Mapping[str, object]]:
        """Read open PRs through whichever contract name the gateway exposes."""
        for name in ("list_open_prs", "open_pull_requests", "pull_requests"):
            method = getattr(self.gateway, name, None)
            if callable(method):
                result = method()
                return result if isinstance(result, Sequence) else []
        return []

    def _arm(self, pr: PullRequest, context: Mapping[str, object]) -> None:
        """Arm auto-merge with the service identity and the gate context."""
        self._call_gateway(
            "arm_auto_merge",
            pr=pr.number,
            actor=self.policy.merge_identity,
            context=context,
        )

    def _rebase(self, pr: PullRequest) -> bool:
        """Rebase the next PR; a missing optional method means nothing to do."""
        for name in ("rebase_pr", "rebase_pull_request", "update_branch"):
            method = getattr(self.gateway, name, None)
            if callable(method):
                return bool(method(pr=pr.number)) or retry_superseded(self.gateway, pr.number, self.on_event)
        return True  # the gateway has no rebase operation; strict checks still apply

    def _tend_in_flight(self, open_prs: Sequence[PullRequest]) -> tuple[MergeDecision | None, set[str], bool]:
        """Keep the armed PR moving, or clear it when it can never merge.

        Returns the pass's wait decision (None when no PR is in flight), the
        PRs this pass disarmed as stuck, and whether the previously armed PR
        merged since the last pass. An armed PR with a conflict or a failed
        required check is disarmed so it cannot hold the queue forever, and
        one that fell behind main is updated, because GitHub's auto-merge
        under strict protection waits for an update nobody else makes.
        """
        stuck: set[str] = set()
        merged_since = False
        if self.state.armed_pr:
            previous = next((pr for pr in open_prs if pr.number == self.state.armed_pr), None)
            if previous is None:
                merged_since = self._tend_ended(self.state.armed_pr)
            elif previous.auto_merge_armed:
                waiting = self._tend_armed(previous)
                if waiting is not None:
                    return waiting, stuck, merged_since
                stuck.add(previous.number)
            # Otherwise it is open but disarmed elsewhere; it may be evaluated
            # again below like any other candidate.
            self.state.armed_pr = None
        for armed_pr in [pr for pr in open_prs if pr.auto_merge_armed and pr.number not in stuck]:
            waiting = self._tend_armed(armed_pr)
            if waiting is not None:
                self.state.armed_pr = armed_pr.number
                return waiting, stuck, merged_since
            stuck.add(armed_pr.number)
        return None, stuck, merged_since

    def _merge_status(self, pr: PullRequest) -> MergeStatus | None:
        """GitHub's view of whether one PR can merge, or None when unreadable.

        A gateway without the operation, or a read that fails, gives None:
        the pass then behaves as before and relies on GitHub's own gate.
        """
        method = getattr(self.gateway, "pr_merge_status", None)
        if not callable(method):
            return None
        try:
            raw = method(pr=pr.number)
        except Exception as error:  # noqa: BLE001 - an unreadable status must not stop the pass
            _LOG.warning("merge status of PR #%s unreadable: %s", pr.number, error)
            return None
        if isinstance(raw, Mapping):
            failed = tuple(str(name) for name in cast("Sequence[object]", raw.get("failed_checks") or ()))
            raw = MergeStatus(state=str(raw.get("state") or "unknown").lower(), failed_checks=failed)
        if not isinstance(raw, MergeStatus):
            return None
        rerun = raw.failed_checks and rerun_setup_failure(self.gateway, pr=pr.number, record=self._record)
        return MergeStatus(state=raw.state) if rerun else raw  # a setup failure is rerun once (issue #1076)

    def _tend_armed(self, pr: PullRequest) -> MergeDecision | None:
        """Keep an armed PR moving; None when it was disarmed as stuck.

        A behind PR is updated on main (GitHub's auto-merge waits for that under strict protection).
        A conflicted or red PR is disarmed, and a clean one left open is merged directly, so the
        next candidate gets its turn instead of the queue waiting forever.
        """
        status = self._merge_status(pr)
        if status is not None and status.stuck:
            self._call_gateway("disarm_auto_merge", pr=pr.number)
            message = f"disarmed PR #{pr.number}: {status.stuck}; the next PR gets its turn"
            self.state.last_action = message
            self._record("merge.disarmed", {"pr": pr.number, "reason": status.stuck}, message)
            return None
        if status is not None and status.behind:
            updated = self._rebase(pr)
            message = (
                f"PR #{pr.number} fell behind main; updated it and waiting for its checks"
                if updated
                else f"PR #{pr.number} fell behind main and could not be updated"
            )
            if not updated:
                self._call_gateway("disarm_auto_merge", pr=pr.number)
                self.state.last_action = message
                self._record("merge.disarmed", {"pr": pr.number, "reason": "behind, update refused"}, message)
                return None
            self.state.last_action = message
            self._record("merge.updated", {"pr": pr.number}, message)
            return MergeDecision("wait", message, pr.number)
        watch = StallWatch(self.state.clean_since, self._now_fn())  # a clean PR holds 5 min at most (#1217)
        action, message = watch.tend(pr.number, status.state if status else "", self.gateway, self._record)
        return MergeDecision(action, message, pr.number)

    def _pr_merged(self, pr: str) -> bool:
        """Whether a previously armed PR merged; unknown means assume it did."""
        for name in ("pr_merged", "pull_request_merged", "is_merged"):
            method = getattr(self.gateway, name, None)
            if callable(method):
                return bool(method(pr=pr))
        return True

    def _tend_ended(self, pr: str) -> bool:
        """Clear a gone armed PR and, when it merged, write the one ``pr.merged``.

        A previously armed PR that has left the open list ended in one of two
        ways: it merged, or it was closed without merging. Only a positively
        confirmed merge is written down -- as exactly one ``pr.merged`` event
        carrying the merge commit, the actor and the rule the catalogue names.
        Returns whether the PR merged (so the caller knows the next candidate
        must be rebased on the new main). The armed PR is cleared either way,
        so the next pass never rewrites the same merge.
        """
        merged = self._merged_facts(pr).merged
        if merged:
            self._record_self_merged(pr)
        return merged

    def _merged_facts(self, pr: str) -> MergedPullRequest:
        """The adapter's word on a gone armed PR; unmerged unless confirmed."""
        method = getattr(self.gateway, "merged_pull_request", None)
        if not callable(method):
            return MergedPullRequest(merged=self._pr_merged(pr))
        try:
            raw = method(pr=pr)
        except Exception as error:  # noqa: BLE001 - an unreadable PR must not stop the pass
            _LOG.warning("merge facts of PR #%s unreadable: %s", pr, error)
            return MergedPullRequest(merged=self._pr_merged(pr))
        if isinstance(raw, MergedPullRequest):
            return raw
        if isinstance(raw, Mapping):
            return MergedPullRequest(
                merged=bool(raw.get("merged")),
                merge_commit=str(raw.get("merge_commit") or ""),
            )
        return MergedPullRequest(merged=self._pr_merged(pr))

    def _record_self_merged(self, pr: str) -> None:
        """Write the one ``pr.merged`` event for a PR the service armed.

        The payload carries the four facts the catalogue names for a merge:
        the pull request, the merge commit, who merged it (dev-org, since the
        loop armed the auto-merge) and the rule that armed it. ``rule`` falls
        back to the standing green rule when a pass ended without recording
        one.
        """
        merge_commit = self._merge_commit(pr)
        rule = self.state.armed_rule or "green_complete_unprotected"
        message = f"PR #{pr} merged by dev-org"
        self.state.last_action = message
        self._record(
            "pr.merged",
            {"pr": pr, "merge_commit": merge_commit, "by": "dev-org", "rule": rule},
            message,
        )

    def _merge_commit(self, pr: str) -> str:
        """The merge commit SHA of a merged PR the service had armed."""
        facts = self._merged_facts(pr)
        if facts.merged:
            return facts.merge_commit
        return ""

    def _merge_rule(self, pr: PullRequest) -> str:
        """The ``pr.merged`` rule that a PR armed by this pass will carry.

        A loop-armed PR is dev-org's own merge of a green, complete change:
        the ``green_complete_unprotected`` rule. A protected class that the
        operator granted autonomous merging is treated as approved by the
        operator and carries the ``operator_approved`` rule.
        """
        if pr.protected:
            return "operator_approved"
        return "green_complete_unprotected"

    def _main_sha(self, prs: Sequence[PullRequest]) -> str:
        """The base head, from a PR snapshot or the gateway when available."""
        for pr in prs:
            if pr.main_sha:
                return pr.main_sha
        method = getattr(self.gateway, "main_head_sha", None)
        if callable(method):
            return str(method())
        return ""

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
            if not self._is_stale_for_release(pr):
                return MergeDecision("skip", left_reason(pr.number), pr.number)  # red says so (#1493)
            return MergeDecision(
                "release",
                "a stale partial PR is never armed; its work is tagged and the issue released for a re-pick",
                pr.number,
            )
        return MergeDecision("skip", "a draft or partial PR is never armed", pr.number)

    def _is_stale_for_release(self, pr: PullRequest) -> bool:
        """Whether a partial draft has shown no advancement for the stale bound.

        "No advancement" is measured from the PR's ``updated_at`` (t-GH-829):
        that instant moves on every commit to the head, an un-draft, and a
        fresh pick's push, so an ``updated_at`` older than the bound means
        nothing has advanced it for that long. An unknown or unreadable
        ``updated_at`` is treated as not stale, so a caller that cannot answer
        staleness never releases a live draft on a guess.
        """
        if not pr.updated_at:
            return False
        try:
            updated = datetime.fromisoformat(pr.updated_at)
        except TypeError, ValueError:
            return False
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=UTC)
        return (self._now_fn() - updated) >= timedelta(seconds=self.policy.stale_draft_bound_s)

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
        issue = _issue_number_from_branch(pr.branch)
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

    @property
    def _can_resolve_conflict(self) -> bool:
        """Whether the gateway can classify and repair a merge-conflicted PR.

        Resolving a conflict is git and GitHub work, so it is possible only when
        the gateway exposes the ``ConflictResolutionGateway`` surface. A gateway
        without it cannot repair a conflict, and every conflicted PR is passed
        over for a person, exactly as the loop did before (ADR-DEV-012).
        """
        return isinstance(self.gateway, ConflictResolutionGateway)

    def _tend_conflict(self, pr: PullRequest, _decision: MergeDecision) -> MergeDecision | None:
        """Repair one conflicted own PR, or None when there is nothing to repair.

        Only a dirty (rebase-conflicted) PR that is dev-org's own delivery can
        be repaired, and only a ready (non-partial) PR is considered -- a draft
        or partial PR's staleness is the release backstop's business, not this.
        Returns None when the PR is not a repair candidate, a ``skip`` decision
        when the gateway lacks the surface or its facts cannot be read or the
        conflict falls outside the automatic repairs, and the one repair
        decision of t-GH-868 when it is within them.
        """
        if pr.draft or pr.is_partial:
            return None
        if not pr.is_own or not self._can_resolve_conflict:
            return None
        status = self._merge_status(pr)
        if status is None or not status.stuck or "conflict" not in status.stuck:
            return None
        return self._perform_conflict(pr)

    def _perform_conflict(self, pr: PullRequest) -> MergeDecision:
        """Classify a conflicted PR's conflict and repair it through the gateway.

        The repair is decided once by :func:`classify_conflict` from the conflicted
        paths the gateway reports, then performed by one gateway call, and the
        result -- the regenerated paths or the preservation tag -- is recorded on
        the trace with the issue the delivery branch names. A gateway that cannot
        read the facts, or a conflict that reaches hand-written code, is passed
        over for a person, never repaired; a repair that fails is recorded and
        passed over so it never holds the pass.
        """
        issue = _issue_number_from_branch(pr.branch)
        try:
            facts = self._call_gateway("pr_conflict", pr=pr.number)
        except Exception as error:  # noqa: BLE001 - an unreadable conflict is passed over
            message = f"conflict of PR #{pr.number} cannot be read: {error}"
            self.state.last_action = message
            self._record("merge.conflict_unreadable", {"pr": pr.number}, message)
            return MergeDecision("skip", message, pr.number)
        if not isinstance(facts, Mapping):
            return MergeDecision(
                "skip",
                f"the conflict of PR #{pr.number} cannot be classified; passed over for a person",
                pr.number,
            )
        conflict = _conflict_facts(facts)
        kind = classify_conflict(**conflict)
        if kind.action not in _CONFLICT_ACTIONS:
            return MergeDecision(
                "skip",
                f"PR #{pr.number}: {kind.reason}",
                pr.number,
            )
        try:
            if kind.action == "regenerate":
                commands = _conflict_commands(kind.paths)
                regenerated = self._call_gateway(
                    "regenerate_conflict_pr",
                    pr=pr.number,
                    branch=pr.branch,
                    paths=kind.paths,
                    commands=commands,
                )
                regenerated_paths = tuple(
                    str(path)
                    for path in (
                        regenerated if isinstance(regenerated, (list, tuple, frozenset, set)) else ()
                    )
                )
                message = (
                    f"regenerated the machine-written conflict of PR #{pr.number} for issue "
                    f"#{issue}: took main's version and reran the script for "
                    + (", ".join(regenerated_paths) if regenerated_paths else "the generated files")
                )
                event = "merge.conflict_regenerated"
                payload: dict[str, object] = {
                    "pr": pr.number,
                    "branch": pr.branch,
                    "issue": issue,
                    "paths": list(regenerated_paths) if regenerated_paths else list(kind.paths),
                }
            else:
                tag = self._call_gateway(
                    "close_removed_code_pr",
                    pr=pr.number,
                    branch=pr.branch,
                    head_sha=pr.head_sha,
                    issue=issue,
                    removed=kind.paths,
                )
                tag_name = str(tag or "")
                message = (
                    f"closed PR #{pr.number} for issue #{issue} because its conflict "
                    f"touches code main removed ({', '.join(kind.paths)}); the head is "
                    f"preserved as {tag_name or '<no tag>'} and the issue is delivered again from main"
                )
                event = "merge.conflict_closed_removed"
                payload = {
                    "pr": pr.number,
                    "branch": pr.branch,
                    "issue": issue,
                    "removed": list(kind.paths),
                    "tag": tag_name,
                }
        except Exception as error:  # noqa: BLE001 - a failed repair is recorded and passed over
            message = f"cannot resolve the conflict of PR #{pr.number}: {error}"
            self.state.last_action = message
            self._record("merge.conflict_failed", {"pr": pr.number}, message)
            return MergeDecision("skip", message, pr.number)
        self.state.last_action = message
        self._record(event, payload, message)
        # ``kind.action`` is one of the two repair actions here -- the classifier
        # passed over every other kind before this point -- so it is a legal
        # decision action even though the classifier's own literal is wider.
        return MergeDecision(cast("DecisionAction", kind.action), message, pr.number)

    def _call_gateway(self, name: str, **kwargs: object) -> object:
        """Call a gateway method, passing only the keyword arguments it accepts."""
        method = getattr(self.gateway, name)
        return _call_supported(method, **kwargs)

    def _save(self) -> None:
        """Persist state when a store is bound."""
        if self.store is not None:
            self.store.save(self.state)

    def _record(self, event_type: str, payload: dict[str, object], message: str) -> None:
        """Log the decision and send it to the caller's event sink."""
        _LOG.info("%s", message)
        if self.on_event is not None:
            self.on_event(event_type, payload)


def _call_supported(method: Callable[..., object], **kwargs: object) -> object:
    """Call ``method`` with the subset of keyword arguments it declares."""
    try:
        parameters = inspect.signature(method).parameters
    except TypeError, ValueError:
        return method(**kwargs)
    if any(parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()):
        return method(**kwargs)
    accepted = {name: value for name, value in kwargs.items() if name in parameters}
    return method(**accepted)
