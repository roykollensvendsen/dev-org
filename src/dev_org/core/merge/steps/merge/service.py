"""The merge service: decide and arm automatic merges behind the gates.

It wires the steps together: the gate checks of ``gates.py``, the conflict
pass of ``conflict_pass.py``, the arming of ``arm_every.py`` and the partial
release; the GitHub work stays behind the gateway contracts.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import cast

from dev_org.core.merge.ci.ci_rerun import rerun_cancelled_checks, rerun_setup_failure
from dev_org.core.merge.drafts.dead_draft import drop_dead_drafts
from dev_org.core.merge.gate.merge_pass import StallWatch, retry_superseded
from dev_org.core.merge.steps.merge.arm_every import ArmEvery, no_candidate_reason
from dev_org.core.merge.steps.merge.auto_merged import record_auto_merged
from dev_org.core.merge.steps.merge.conflict_pass import ConflictPass
from dev_org.core.merge.steps.merge.gates import Gates
from dev_org.core.merge.steps.merge.hand_merged import record_hand_merged
from dev_org.core.merge.steps.merge.merged_record import issues_closed_by, write_merge_record
from dev_org.core.merge.steps.merge.model import (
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
from dev_org.core.merge.steps.merge.partial_release import PartialRelease
from dev_org.core.merge.steps.merge.review_ask import lift_if_reviewed
from dev_org.core.merge.steps.merge.superseded import close_superseded

_LOG = logging.getLogger("dev_org.core.merge.steps.merge")


class MergeService(Gates, ConflictPass, ArmEvery, PartialRelease):
    """Decide and arm automatic PR merges, every gated PR in one pass.

    The gate checks are the ``Gates`` step, repairing a conflicted PR is the
    ``ConflictPass`` step, and releasing a stale partial draft is the
    ``PartialRelease`` step.
    """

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
        delivery_running: Callable[[str], bool] | None = None,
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
        self.delivery_running = delivery_running  # issue number -> a live delivery holds it (#1739)
        self._issues_now: dict[str, str] = {}  # this pass's open PRs, to the issue each closes (#5544)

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
        open_prs = [self._lift_review_hold(pr) for pr in self._gather_open_prs(prs)]
        main_sha = self._main_sha(open_prs)
        armed = {*self.state.armed_open, self.state.armed_pr or ""}  # merges the service writes itself

        # A PR armed by an earlier pass is in flight: it is tended, and while it
        # waits no repair runs, but the gated PRs behind it are armed. A release
        # leaves main alone, so it never waits for the merge (issue #2770).
        waiting, stuck, merged_since = self._tend_in_flight(open_prs)
        other_merged = self._record_other_merges(open_prs, armed)  # runs every pass, whatever merged
        merged_since = merged_since or other_merged or self._main_moved(main_sha)

        decisions = [(pr, self.evaluate(pr)) for pr in open_prs]
        released = self._first_release(decisions)
        if released is not None:  # a release no longer keeps the green PRs unarmed (issue #4553)
            return self._arm_after_release(released, decisions, (waiting, stuck, merged_since), main_sha)
        acted = self._first_repair(decisions) if waiting is None else None
        if acted is not None:
            return acted

        # Every PR that clears the gates is armed in this pass (issue #1376);
        # an armed PR still in flight no longer holds the ones behind it.
        return self._arm_every(decisions, (waiting, stuck, merged_since), main_sha)

    def _record_other_merges(self, open_prs: Sequence[PullRequest], armed: set[str]) -> bool:
        """Write the merges this pass sees beside the tracked PR; say whether an auto-merge made one.

        An armed PR GitHub merged on its own is written as an auto-merge (issue #4380), and one the
        service never armed as the operator's merge by hand (issue #5544).
        """
        auto_merged = record_auto_merged(
            self.state.armed_open, (pr.number for pr in open_prs), self._merged_facts, self._write_merged
        )
        open_now = {pr.number: self._issues_now.get(pr.number, "") for pr in open_prs}
        record_hand_merged(self.state.seen_open, open_now, armed, self._hand_facts, self._write_merged)
        return bool(auto_merged)

    def _gather_open_prs(self, prs: Sequence[PullRequest | Mapping[str, object]] | None) -> list[PullRequest]:
        """The open, unmerged PRs of this pass, with dead drafts dropped."""
        raw_prs = list(prs) if prs is not None else list(self._list_open_prs())
        self._issues_now = issues_closed_by(raw_prs)
        open_prs = [pr for pr in map(_coerce_pr, raw_prs) if not pr.merged]
        live = drop_dead_drafts(self.gateway, open_prs, self._record)
        return close_superseded(self.gateway, live, self._record)  # issue #3261

    def _lift_review_hold(self, pr: PullRequest) -> PullRequest:
        """``pr`` let go from the hold this service put on it, once its reviews are there (issue #2679)."""
        asked = self.state.review_asked
        return lift_if_reviewed(
            asked, self.gateway, pr, lambda p: self._gate_reviews(p) is None, self._record
        )

    def _main_moved(self, main_sha: str | None) -> bool:
        """Whether main moved since the last pass saw it."""
        last = self.state.last_main_sha
        return bool(main_sha and last and main_sha != last)

    def _first_release(self, decisions: Sequence[tuple[PullRequest, MergeDecision]]) -> MergeDecision | None:
        """Release the first draft or partial delivery that can be released, if any.

        A draft or partial delivery is not a merge candidate, but it must not
        freeze its own issue: the release decision (BH3, BL5) tags the work on
        origin, closes the draft PR, and removes the branch claim so the issue
        is eligible again. One release per pass, before any arming. A release
        that fails (a 403 on a tag whose commit changes a workflow, 12.12) is
        recorded and passed over, so it never keeps the next release or the
        arming from happening on every later pass.
        """
        for pr, decision in decisions:
            if decision.action != "release":
                continue
            released = self._perform_release(pr, decision)
            if released.action == "release":
                return released
        return None

    def _first_repair(self, decisions: Sequence[tuple[PullRequest, MergeDecision]]) -> MergeDecision | None:
        """Repair the first conflicted own PR that can be repaired, if any.

        A conflicted own PR need not be left for a person (t-GH-868): the pass
        classifies each dirty PR's conflict and repairs one per pass before any
        candidate is armed. A repair that fails is recorded and passed over, so
        it never holds the next repair or the arming on every later pass.
        """
        for pr, decision in decisions:
            repair = self._tend_conflict(pr, decision)
            if repair is not None and repair.action != "skip":
                return repair
        return None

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
        waiting, merged_since = self._tend_tracked(open_prs, stuck)
        if waiting is not None:
            return waiting, stuck, merged_since
        return self._tend_other_armed(open_prs, stuck), stuck, merged_since

    def _tend_tracked(
        self, open_prs: Sequence[PullRequest], stuck: set[str]
    ) -> tuple[MergeDecision | None, bool]:
        """Tend the PR an earlier pass armed: its wait decision, and whether it merged since.

        A tracked PR no longer open has ended; one still armed is tended and,
        when it is stuck, added to ``stuck``. The tracked PR is cleared unless
        it is still waiting; one disarmed elsewhere is evaluated again like any
        other candidate.
        """
        armed = self.state.armed_pr
        if not armed:
            return None, False
        previous = next((pr for pr in open_prs if pr.number == armed), None)
        merged_since = previous is None and self._tend_ended(armed)
        if previous is not None and previous.auto_merge_armed and previous.is_own:
            waiting = self._tend_armed(previous)
            if waiting is not None:
                return waiting, False
            stuck.add(previous.number)
        self.state.armed_pr = None
        return None, merged_since

    def _tend_other_armed(self, open_prs: Sequence[PullRequest], stuck: set[str]) -> MergeDecision | None:
        """Tend every other armed own PR until one waits; that one becomes the tracked PR.

        A PR a person opened and armed is theirs: it is never rebased, disarmed or merged (issue #5776).
        """
        tended = [pr for pr in open_prs if pr.auto_merge_armed and pr.is_own and pr.number not in stuck]
        for armed_pr in tended:
            waiting = self._tend_armed(armed_pr)
            if waiting is not None:
                self.state.armed_pr = armed_pr.number
                return waiting
            stuck.add(armed_pr.number)
        return None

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
        return self._after_rerun(pr, raw) if raw.failed_checks else raw

    def _after_rerun(self, pr: PullRequest, red: MergeStatus) -> MergeStatus:
        """A red PR's status once its checks had their one rerun, if the change is not to blame.

        A cancelled check (issue #4597) and a failure in setting up a job
        (issue #1076) are rerun; the PR then waits for its checks again.
        """
        asked = self.state.cancelled_reruns
        outcome = rerun_cancelled_checks(
            self.gateway, pr=pr.number, failed=red.failed_checks, asked=asked, record=self._record
        )
        if outcome == "twice":
            return replace(red, cancelled_twice=True)
        if outcome == "rerun" or rerun_setup_failure(self.gateway, pr=pr.number, record=self._record):
            return MergeStatus(state=red.state)
        return red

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
        self.state.armed_open.pop(pr, None)  # written here, never again as an auto-merge (issue #4380)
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
                merged_by=str(raw.get("merged_by") or ""),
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
        self.state.last_action = f"PR #{pr} merged by dev-org"
        self._write_merged({"pr": pr, "merge_commit": merge_commit, "by": "dev-org", "rule": rule})

    def _write_merged(self, payload: dict[str, object]) -> bool:
        """Write one merge's ``pr.merged`` and merged comment, unless a look wrote them (issue #5544)."""
        issue = self.state.seen_open.get(str(payload.get("pr")), "")
        return write_merge_record(self.gateway, payload, where=(issue, self._now_fn()), emit=self._record)

    def _hand_facts(self, pr: str) -> MergedPullRequest:
        """The merge facts of a PR the service never armed; unmerged when the gateway cannot say."""
        if not callable(getattr(self.gateway, "merged_pull_request", None)):
            return MergedPullRequest()
        return self._merged_facts(pr)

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
