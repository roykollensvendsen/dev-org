"""Arm every PR that clears the gates in one merge pass (issue #1376).

The merge pass used to arm one PR and arm the next only on a later pass,
after the first had merged. Main no longer needs a PR to be up to date before
it merges (15.12: fix a red main forward), so a green, gated PR has no reason
to wait for the one ahead of it. This step walks every evaluated PR once:
it arms each one that clears the gates and that GitHub could merge, and names
each one it passed over with the reason.

The merge service owns the gates, the gateway and the durable state; this
mixin only decides the order of the arming and the one message the pass
gives back.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.merge.gate.rebase_wait import waits_for_rebase
from dev_org.core.merge.steps.merge.conflict_duplicate import close_if_delivered
from dev_org.core.merge.steps.merge.conflict_give_up import (
    RETURN_LIMIT,
    count_return,
    give_up_if_returned,
    last_returned,
    returns_on_head,
)
from dev_org.core.merge.steps.merge.conflict_on_main import close_if_on_main
from dev_org.core.merge.steps.merge.conflict_release import release_if_blocking
from dev_org.core.merge.steps.merge.conflict_resolve import (
    ENGINE_HAS_IT,
    ENGINE_STEP,
    NO_STEP,
    ask_owner,
    hand_back_due,
    hand_back_unrebasable,
    hand_on_any,
    in_conflict,
)
from dev_org.core.merge.steps.merge.conflict_restart import restart_or_set_aside
from dev_org.core.merge.steps.merge.human_overdue import forget_human_waits, note_human_wait, waits_for_human
from dev_org.core.merge.steps.merge.likeness_overdue import forget_likeness_waits, note_likeness_wait
from dev_org.core.merge.steps.merge.move_recheck import BEFORE_MOVE, move_hold
from dev_org.core.merge.steps.merge.review_ask import ask_for_review, review_ask_due
from dev_org.model.contracts.adapter_contracts.conflict import ConflictHandOff
from dev_org.model.contracts.adapter_contracts.gateway import (
    BehindMainRefusedError,
    ClosedRefusedError,
    DraftRefusedError,
    RebaseRefusedError,
)
from dev_org.model.names.branches import issue_number_from_branch

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.core.merge.steps.merge import MergeDecision, MergeState, MergeStatus, PullRequest
    from dev_org.core.merge.steps.merge.conflict_release import Wanting
    from dev_org.core.merge.steps.merge.conflict_resolve import Record

    #: What tending the armed PRs found: an armed PR still in flight (or
    #: None), the PRs disarmed as stuck, and whether a PR merged since.
    InFlight = tuple[MergeDecision | None, set[str], bool]


@dataclass
class _Walk:
    """What one arming pass knows going in and has found so far."""

    waiting: MergeDecision | None
    stuck: set[str]
    merged_since: bool
    main_sha: str
    passed_over: list[str] = field(default_factory=list)
    refused: dict[str, str] = field(default_factory=dict)
    armed: list[tuple[PullRequest, MergeDecision]] = field(default_factory=list)
    human_waiting: set[str] = field(default_factory=set)  # green PRs held by needs:human (issue #5704)

    def gated_out(self, pr: PullRequest, decision: MergeDecision) -> None:
        """Name a PR the gates refused; every PR looked at is named, not only a skipped one (issue #1604)."""
        if self.waiting is None or self.waiting.pr != pr.number:
            self.passed_over.append(f"#{pr.number} ({decision.reason})")


class ArmEvery:
    """The arming step of the merge service: every gated PR, in one pass.

    The merge service supplies the state and the helpers declared below.
    ``ready_wanting`` is set by the caller that reads the board (issue #1411):
    it names the ready issues a PR's files hold back, so a PR in conflict that
    no step takes is released. Left None, such a PR waits as before.
    """

    ready_wanting: Wanting | None = None
    #: When an issue's delivery last started, or None; set by the caller that knows the lanes (issue #2088).
    last_delivered: Callable[[str], datetime | None] | None = None

    if TYPE_CHECKING:
        state: MergeState
        gateway: object

        def _merge_status(self, pr: PullRequest) -> MergeStatus | None: ...
        def _shadow_round(self, pr: PullRequest, decision: MergeDecision) -> MergeDecision: ...
        def _rebase(self, pr: PullRequest) -> bool: ...
        def _record(self, event_type: str, payload: dict[str, object], message: str) -> None: ...
        def _merge_rule(self, pr: PullRequest) -> str: ...
        def _arm(self, pr: PullRequest, context: Mapping[str, object]) -> None: ...
        def _no_candidate(
            self,
            decisions: Sequence[tuple[PullRequest, MergeDecision]],
            stuck: set[str],
            passed_over: list[str],
            refused: Mapping[str, str],
        ) -> MergeDecision: ...

    def _arm_every(
        self,
        decisions: Sequence[tuple[PullRequest, MergeDecision]],
        in_flight: InFlight,
        main_sha: str,
    ) -> MergeDecision:
        """Arm each candidate that clears the gates; return the pass's decision.

        A PR the gates refuse, or one GitHub could not merge (a conflict or a
        failed check), is passed over with its reason. A candidate whose
        branch update is refused is passed over too, so it never holds the PRs
        behind it. In shadow mode the first candidate counts a shadow round
        and nothing is armed. When nothing new is armed, an armed PR still in
        flight is the pass's answer.
        """
        waiting, stuck, merged_since = in_flight
        walk = _Walk(waiting, stuck, merged_since, main_sha)
        for pr, decision in decisions:
            shadow = self._take(pr, decision, walk)
            if shadow is not None:
                return shadow
        waiting_now = {pr.number for pr, _ in decisions if pr.likeness_wait}
        forget_likeness_waits(self.state.likeness_waits, waiting_now, self._record)
        forget_human_waits(self.state.human_waits, walk.human_waiting, self._record)
        if not walk.armed:
            return self._none_armed(decisions, (waiting, stuck), walk.passed_over, walk.refused)
        return self._armed_answer(walk)

    def _arm_after_release(
        self,
        released: MergeDecision,
        decisions: Sequence[tuple[PullRequest, MergeDecision]],
        in_flight: InFlight,
        main_sha: str,
    ) -> MergeDecision:
        """Arm every gated PR in the pass that released a stale draft too (issue #4553).

        A release used to end the pass before any arming. On 26 Dec two passes
        in a row released a partial draft, so PR #4539 stood green and unarmed
        for 14 minutes. The answer stays the release, with the PRs armed after it.
        """
        others = [(pr, decision) for pr, decision in decisions if pr.number != released.pr]
        armed = self._arm_every(others, in_flight, main_sha)
        reason = f"{released.reason}; {armed.reason}" if armed.armed_prs else released.reason
        self.state.last_action = reason
        return replace(released, reason=reason, armed_prs=armed.armed_prs, refused_prs=armed.refused_prs)

    def _take(self, pr: PullRequest, decision: MergeDecision, walk: _Walk) -> MergeDecision | None:
        """Leave ``pr`` alone for the first reason that applies, in order, or arm it.

        The reasons, in order: disarmed as stuck, refused by the gates, in
        conflict or failed on GitHub, last checked before the layer-folder
        move, and not updated on main. In shadow mode the first candidate's
        shadow round is returned instead of arming.
        """
        if pr.number in walk.stuck:
            return None
        if not decision.ok:
            walk.gated_out(pr, decision)
            self._hold(pr, decision, walk)
            return None
        status = self._merge_status(pr)
        if status is not None and status.stuck:
            walk.passed_over += self._stuck(pr, status.stuck, walk.main_sha, walk.refused)
            return None
        if self.state.shadow_active():
            return self._shadow_round(pr, decision)
        if self._rechecked_after_move(pr, walk):
            return None
        if self._updated(pr, walk, behind=status is not None and status.behind):
            self._arm_taken(pr, decision, walk)
        return None

    def _rechecked_after_move(self, pr: PullRequest, walk: _Walk) -> bool:
        """Leave ``pr`` unarmed when its checks predate the layer-folder move, and start new ones (#6686).

        It is armed on a later pass, never in this one: GitHub may still call
        the old head clean, and an arm would then merge it at once.
        """
        hold = move_hold(self.gateway, pr.number)
        if not hold:
            return False
        if hold == BEFORE_MOVE:
            if not self._updated(pr, walk, behind=True):
                return True  # the refusal is named and handed on already
            self._record("merge.updated", {"pr": pr.number, "reason": hold}, f"PR #{pr.number} {hold}")
        walk.passed_over.append(f"#{pr.number} ({hold})")
        return True

    def _arm_taken(self, pr: PullRequest, decision: MergeDecision, walk: _Walk) -> None:
        """Arm ``pr``; hand it back when GitHub cannot rebase it, and go on (issue #4727).

        GitHub refused to arm PR #4625 while calling it clean, and the refusal
        ended the pass, so no green PR behind it was armed.
        """
        try:
            self._arm_one(pr, decision)
        except RebaseRefusedError:
            walk.refused[pr.number] = self._place_unrebasable(pr)
            return
        except DraftRefusedError:  # drafted by another pass since the read (issue #4868)
            walk.passed_over.append(f"#{pr.number} (a draft since the pass read it)")
            return
        except ClosedRefusedError:  # closed since the read, as PR #4997 was (issue #5014)
            walk.passed_over.append(f"#{pr.number} (closed since the pass read it)")
            return
        except BehindMainRefusedError:  # clean on GitHub yet behind main, as PR #6665 was (issue #6688)
            walk.passed_over.append(f"#{pr.number} ({self._update_behind(pr)})")
            return
        walk.armed.append((pr, decision))

    def _update_behind(self, pr: PullRequest) -> str:
        """Ask for a branch update of a PR GitHub refused as behind main; say how it went.

        GitHub did not mark PR #6665 as behind, so the pass never updated it,
        and the same refusal would end every pass until someone did.
        """
        if self._rebase(pr):
            return "behind main; branch updated"
        return "behind main; branch update refused"

    def _hold(self, pr: PullRequest, decision: MergeDecision, walk: _Walk) -> None:
        """Ask for the review a gated-out PR needs, time its wait, and hand on its conflict (issue #5786)."""
        if decision.needs_review:
            self._ask_review(pr, decision)
        self._tend_held(pr, walk)
        if decision.needs_review and not pr.likeness_wait:  # the likeness wait hands on its own
            self._hand_on_conflict(pr, walk)

    def _hand_on_conflict(self, pr: PullRequest, walk: _Walk) -> None:
        """Send a held PR in conflict to the conflict step; it is already named as gated out."""
        status = self._merge_status(pr)
        if status is not None and in_conflict(status):
            self._stuck(pr, status.stuck, walk.main_sha, walk.refused)

    def _tend_held(self, pr: PullRequest, walk: _Walk) -> None:
        """Time the wait of a PR held for the likeness check, or for a person under needs:human."""
        if pr.likeness_wait:
            self._tend_likeness(pr, walk)
        elif pr.is_held and waits_for_human(pr, self._merge_status(pr)):  # issue #5704
            note_human_wait(self.state.human_waits, pr, self._now(), self._record)
            walk.human_waiting.add(pr.number)

    def _tend_likeness(self, pr: PullRequest, walk: _Walk) -> None:
        """Hand back the conflict of a PR held for the likeness check, and time its wait (issue #3798).

        The hold still stops the merge; it no longer hides a conflict. PR #3771
        sat in conflict for 35 minutes because the pass skipped it.
        """
        note_likeness_wait(self.state.likeness_waits, pr, self._now(), self._record)
        self._hand_on_conflict(pr, walk)

    def _ask_review(self, pr: PullRequest, decision: MergeDecision) -> None:
        """Tell the owner ``pr`` waits for a review, unless a failed check sends it back (#2679, #5786)."""
        if review_ask_due(self._merge_status(pr)):
            ask_for_review(self.state.review_asked, self.gateway, pr, decision.reason, self._record)

    def _updated(self, pr: PullRequest, walk: _Walk, *, behind: bool) -> bool:
        """Bring ``pr`` up to date on main when it needs it; hand it on when that is refused."""
        if not (walk.merged_since or behind) or self._rebase(pr):
            return True
        if not returns_on_head(self.state.conflict_returns, pr):  # a sent-back PR is known (issue #2889)
            message = f"PR #{pr.number} could not be updated on main; passed over for the next PR"
            self._record("merge.rebase_blocked", {"pr": pr.number}, message)
        walk.refused[pr.number] = self._place_refused(pr)
        return False

    def _armed_answer(self, walk: _Walk) -> MergeDecision:
        """The pass's answer when it armed at least one PR: the first, with the pass's one message."""
        first, first_decision = walk.armed[0]
        if walk.waiting is None:  # the PR in flight stays the one whose merge is written down
            self.state.armed_pr = first.number
            self.state.armed_rule = self._merge_rule(first)
        self.state.last_main_sha = walk.main_sha or self.state.last_main_sha
        in_flight_reason = walk.waiting.reason if walk.waiting is not None else ""
        message = _pass_message(in_flight_reason, walk.armed, walk.passed_over, walk.refused)
        self.state.last_action = message
        armed = tuple(pr.number for pr, _ in walk.armed)
        answer = replace(first_decision, action="arm", reason=message, pr=first.number, armed_prs=armed)
        return replace(answer, refused_prs=tuple(walk.refused))

    def _none_armed(
        self,
        decisions: Sequence[tuple[PullRequest, MergeDecision]],
        tended: tuple[MergeDecision | None, set[str]],
        passed_over: list[str],
        refused: Mapping[str, str],
    ) -> MergeDecision:
        """The pass's answer when it armed nothing; a handed-back PR never hides the others (issue #1604)."""
        waiting, stuck = tended
        if waiting is not None and not refused:
            return waiting
        decision = self._no_candidate(decisions, stuck, passed_over, refused)
        decision = replace(decision, refused_prs=tuple(refused))
        if waiting is None:
            return decision
        self.state.last_action = f"{waiting.reason}; {self.state.last_action}"
        return replace(decision, reason=f"{waiting.reason}; {decision.reason}")

    def _stuck(self, pr: PullRequest, stuck: str, main_sha: str, refused: dict[str, str]) -> list[str]:
        """Hand a PR in conflict on once per main head; else name it as passed over.

        Every PR in conflict is offered, not only one the pass tried to update
        (issue #1498): a PR that went into conflict was otherwise only named.
        """
        if "conflict" not in stuck or not isinstance(self.gateway, ConflictHandOff):
            return [f"#{pr.number} ({stuck})"]
        offered: dict[str, str] = self.__dict__.setdefault("_conflict_offered", {})
        # A return older than the delivery bound is handed back again even on
        # the same head, so an engine that never pushed is reminded and the
        # pass can close the PR before the conflict rule names it (issue #4435).
        if offered.get(pr.number) == (main_sha or "?") and not hand_back_due(
            self.state.conflict_returns, pr, self._now()
        ):
            return [f"#{pr.number} ({stuck})"]
        offered[pr.number] = main_sha or "?"
        refused[pr.number] = self._place_refused(pr)
        return []

    def _place_refused(self, pr: PullRequest) -> str:
        """Hand a PR that cannot be updated on; release it when it holds ready work (issue #1411).

        A PR already returned three times on its head is closed instead (issue #1956).
        One sent back on the head it still has is only counted, never sent back or
        written about again: PR #2868 was sent back 19 times in half an hour (issue #2889).
        """
        return self._place(pr, hand_on_any)

    def _place_unrebasable(self, pr: PullRequest) -> str:
        """Hand back a PR GitHub cannot rebase commit by commit, under the same return limit (issue #4727)."""
        return self._place(pr, hand_back_unrebasable)

    def _place(self, pr: PullRequest, hand: Callable[[object, str, Record], str]) -> str:
        """Close, count or ``hand`` on a PR that cannot be updated; else release it or ask the owner."""
        returns = self.state.conflict_returns
        given_up = give_up_if_returned(returns, self.gateway, pr, self._record)
        if given_up:
            return f"no step after {RETURN_LIMIT} returns, so closed as {given_up}"
        if returns_on_head(returns, pr):
            count_return(returns, pr, self._now(), self._delivered(pr))
            return f"{ENGINE_HAS_IT}, {waits_for_rebase(last_returned(returns, pr))}"
        step = hand(self.gateway, pr.number, self._record)
        if step == ENGINE_STEP:
            count_return(returns, pr, self._now(), self._delivered(pr))
        if step != NO_STEP:
            return step
        tag = release_if_blocking(self.gateway, pr, self.ready_wanting, self._record)
        if tag:
            return f"no step, so released as {tag}"
        restarted = restart_or_set_aside(self.gateway, pr, self._record)
        if restarted:
            return restarted
        return self._ask_owner_unless_on_main(pr) or step

    def _ask_owner_unless_on_main(self, pr: PullRequest) -> str | None:
        """Close ``pr`` as a duplicate or when main carries its change; else ask the owner (#5074, #5277)."""
        duplicate = close_if_delivered(self.gateway, pr, self._record)
        if duplicate:
            return duplicate
        on_main = close_if_on_main(self.gateway, pr, self._record)
        if on_main.step:
            return on_main.step
        return ask_owner(self.gateway, pr.number, self._record, branch=pr.branch, checked=on_main.note)

    def _now(self) -> datetime:
        """The moment a return is counted at; a test replaces it with its own clock."""
        return datetime.now(UTC)

    def _delivered(self, pr: PullRequest) -> datetime | None:
        """When ``pr``'s issue was last delivered, or None when no caller says."""
        issue = issue_number_from_branch(pr.branch)
        if self.last_delivered is None or issue is None:
            return None
        return self.last_delivered(issue)

    def _arm_one(self, pr: PullRequest, decision: MergeDecision) -> None:
        """Arm one PR under the service identity and write its ``merge.armed``."""
        not_partial = not (pr.draft or pr.is_partial)
        self._arm(pr, {"not_partial": not_partial, "risk_satisfied": True, "review_satisfied": True})
        self.state.armed_open[pr.number] = self._merge_rule(pr)  # its merge is written down (issue #4380)
        message = f"armed auto-merge for PR #{pr.number}: {decision.reason}"
        self._record("merge.armed", {"pr": pr.number, "risk": pr.risk, "reason": decision.reason}, message)


def _pass_message(
    in_flight: str,
    armed: Sequence[tuple[PullRequest, MergeDecision]],
    passed_over: Sequence[str],
    refused: Mapping[str, str],
) -> str:
    """The pass's one message: each PR armed, each passed over, each not updated, with why."""
    parts = [in_flight] if in_flight else []
    parts += [f"armed auto-merge for PR #{pr.number}: {why.reason}" for pr, why in armed]
    message = "; ".join(parts)
    message += "; passed over " + "; ".join(passed_over) if passed_over else ""
    if refused:
        message += "; " + handed_text(refused)
    return message


def no_candidate_reason(
    decisions: Sequence[tuple[PullRequest, MergeDecision]],
    passed_over: Sequence[str],
    refused: Mapping[str, str],
) -> str:
    """Why nothing was armed: each PR passed over and each handed back, never one alone (issue #1604)."""
    parts = ["passed over " + "; ".join(passed_over)] if passed_over else []
    parts += [handed_text(refused)] if refused else []
    if parts:
        return "no mergeable PR; " + "; ".join(parts)
    return decisions[0][1].reason if decisions else "no open PR"


def handed_text(refused: Mapping[str, str]) -> str:
    """Name each PR the pass could not update and the step it went to."""
    return "; ".join(f"#{number} not updated, handed to {refused[number]}" for number in sorted(refused))
