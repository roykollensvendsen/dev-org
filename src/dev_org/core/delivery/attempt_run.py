"""One delivery attempt, from the engine run to the verdict, in a file of its own (issue #2281).

``DeliveryRunner._deliver_claimed`` reads the issue, prepares the working copy
and wraps the attempt in its aborted-work self-heal. What happens inside one
attempt (the engine's run, the catch-up with main, the checks, the outcome,
the pull request and what becomes of a draft) lives here, unchanged, in
:class:`AttemptRunMixin`, which the runner inherits like its other steps.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING

from dev_org.agents.protocol import DeliveryPartialError, EngineError, ModelUnknownError
from dev_org.core import ci_budget, draft_body, draft_retry, released_split, retry_failures
from dev_org.core.actual_files import record as record_actual_files
from dev_org.core.checks_handback import hand_back_red_checks
from dev_org.core.ci_handback import stop_after_merge
from dev_org.core.delivery import endings
from dev_org.core.delivery import messages as msg
from dev_org.core.delivery.attempt_steps import AttemptStepsMixin
from dev_org.core.delivery.checks import ChecksMixin
from dev_org.core.delivery.errors import DeliveryError
from dev_org.core.delivery.generators import rewrite_generated
from dev_org.core.delivery.git_steps import GitStepsMixin
from dev_org.core.delivery.open_pr import Opening, open_reviewed_pr
from dev_org.core.delivery.pr_body import PrBodyMixin
from dev_org.core.delivery.workspace import DEV_ORG_ACTOR, WorkspaceStepsMixin
from dev_org.core.draft_promote import require_ready
from dev_org.core.lifecycle import OUTCOME_PARTIAL, AttemptOutcome, attempt_outcome
from dev_org.core.module_scope import module_brief, refuse_strays
from dev_org.core.workspace import rebase

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.delivery.engine_report import EngineReport
    from dev_org.state.models import Attempt, Task

__all__ = ["AttemptRun", "AttemptRunMixin"]


@dataclass(frozen=True)
class AttemptRun:
    """The facts one attempt is about: the issue, its task and attempt, and the branch."""

    external_id: str
    title: str
    issue: dict[str, object]
    task: Task
    attempt: Attempt
    branch: str

    def ids(self) -> tuple[str, str, str]:
        """The task, attempt and issue identities, in the order the draft helpers take them."""
        return (self.task.id, self.attempt.id, self.external_id)


@dataclass(frozen=True)
class _EngineRun:
    """What the engine's run left: its commit, why it was cut short, and its time."""

    commit: str
    partial_reason: str
    budget: int
    started: float


@dataclass(frozen=True)
class _Verdict:
    """The attempt's verified head, its checks and the one outcome they decide."""

    report: EngineReport | None
    verification: dict[str, object]
    verified_head: str
    outcome: AttemptOutcome


def _checks_failed(verification: dict[str, object]) -> bool:
    """Whether any local check result in ``verification`` failed (issue #251)."""
    raw_results = verification.get("results", [])
    if not isinstance(raw_results, list):
        return False
    return any(isinstance(raw, dict) and not raw.get("passed") for raw in raw_results)


class AttemptRunMixin(AttemptStepsMixin, ChecksMixin, PrBodyMixin, WorkspaceStepsMixin, GitStepsMixin):
    """One attempt: run the engine, then rebase, verify, and open the PR (issue #2281)."""

    if TYPE_CHECKING:
        engine_budget_s: int
        _step: str
        _attempt_number: int
        _continued_pr: str | None
        _draft_kept: bool
        _draft_released: bool
        _ended_facts: dict[str, object]

        def architecture_directive(self) -> str:
            """The architecture brief the runner appends to every mandate."""

    def _run_attempt(self, run: AttemptRun, review_amendment: str = "") -> dict[str, object]:
        """One attempt: run the engine, then rebase, verify, and open the PR.

        Extracted so ``deliver`` can wrap the whole attempt with its
        aborted-work self-heal: this method either returns the delivery
        summary (a PR was opened) or raises ``DeliveryError`` explaining where
        it stopped without completing the issue. It is the engine adapter that
        owns how its engine works (commit or not); the engine returns the
        commit sha the delivery produced. The core never polls git or knows
        the engine's internals. A partial delivery (budget reached, or a run
        that committed but left uncommitted work) is signalled with
        ``DeliveryPartial``: the work is committed and carried, but the
        delivery is not complete (issue #251). ``review_amendment`` is the
        operator's request-for-changes, already composed by ``deliver`` from
        the delivery's own pull request (GIT-R28); it is appended to the
        mandate so the engine answers the review on the same branch.
        """
        engine_run = self._engine_commit(run, self._attempt_mandate(run, review_amendment))
        verdict = self._verdict(run, engine_run)
        draft, pr_number = self._open_attempt_pr(run, verdict)
        self._settle_draft(run, verdict, draft=draft, pr_number=pr_number)
        return {
            "task_id": run.task.id,
            "external_id": run.external_id,
            "branch": run.branch,
            "commit": engine_run.commit,
            "verified_head": verdict.verified_head,
            "pr": pr_number,
            "partial": bool(engine_run.partial_reason),
            "draft": bool(draft),
            "outcome": verdict.outcome.kind,
            "complete": verdict.outcome.complete,
        }

    def _attempt_mandate(self, run: AttemptRun, review_amendment: str) -> str:
        """The engine's mandate: the issue body, the briefs, the last failures and any review."""
        body = str(run.issue.get("body") or "")
        directive = self.architecture_directive() + module_brief(run.issue, self._active_dir())
        # A continued draft's prompt names what failed last time (issue #944).
        mandate = f"{body}{directive}{retry_failures.note(self._git, run.branch, self._continued_pr)}"
        if review_amendment:
            mandate = f"{mandate}\n\n{review_amendment}"
        return mandate

    def _engine_commit(self, run: AttemptRun, mandate: str) -> _EngineRun:
        """Run the engine on ``mandate`` and return what its run left."""
        task, attempt, external_id = run.task, run.attempt, run.external_id
        partial_reason = ""
        try:
            # The engine's budget leaves the local checks their measured time plus a margin (t-GH-931).
            engine_budget, engine_started = self._engine_work_budget_s(), time.monotonic()
            self._record_checks_time_reserve(task=task, attempt=attempt, external_id=external_id)
            commit = self.engine.deliver_issue(
                task=task,
                attempt=attempt,
                mandate=mandate,
                budget=f"{engine_budget}s",
                workspace=str(self._active_dir()),
            )
        except DeliveryPartialError as cut_short:  # not ``partial``: functools.partial is used below
            commit, partial_reason = cut_short.commit, cut_short.reason
        except ModelUnknownError as error:
            # The one cause the operator can act on by naming another model: it is reported as
            # such, and the delivery ends here, never retrying the engine's default (DEL-R41).
            self._emit_engine_error(error, task=task, attempt=attempt, external_id=external_id)
            message = f"model unknown: {error}"
            raise DeliveryError(message) from None
        except EngineError as error:
            self._emit_engine_error(error, task=task, attempt=attempt, external_id=external_id)
            message = f"the engine could not deliver: {error}"
            raise DeliveryError(message) from None
        finally:
            # One ``session.usage`` record per engine session, however it ended (LOG-R24): the
            # usage the engine reported, its phase (LOG-R34) and its model's price with its source.
            # A failed session still spent tokens; a record lacking tokens or price keeps an
            # unknown cost. The write is best-effort and never changes the delivery.
            self._record_session_usage(task=task, attempt=attempt, external_id=external_id)
        return _EngineRun(commit, partial_reason, engine_budget, engine_started)

    def _publish_attempt(self, run: AttemptRun, budget: int) -> tuple[Callable[[], object], ...]:
        """Catch up with main, clean the commits, push, and return the steps that republish."""
        task, attempt, branch = run.task, run.attempt, run.branch
        host = self._rebase_host()  # main may have moved: rebase now and after a hand-back fix (#2152, #1075)
        catch_up = partial(
            rebase.rebase_onto_main, host, branch=branch, task=task, attempt=attempt, budget=budget
        )
        catch_up()
        # Changelog edits out (t-GH-868), strays refused (#1029), trailers on (GIT-R7, GIT-R3).
        msg.expunge_changelog_edits(self._history(), branch)
        refuse_strays(run.issue, self._changed_paths(branch), error=DeliveryError)
        (
            regenerate := partial(rewrite_generated, self._active_dir(), self._git)
        )()  # stale generated blocks (#2164)
        self._retrail(branch)
        # A message fault goes back to the engine once (issue #943); only one that survives stops here.
        mending = self._mending(task=task, attempt=attempt, budget=budget, branch=branch)
        msg.mend_delivery_messages(self._history(), branch, mending)
        self._push(branch=branch)
        return (catch_up, regenerate, partial(self._retrail, branch), partial(self._push, branch=branch))

    def _verdict(self, run: AttemptRun, engine_run: _EngineRun) -> _Verdict:
        """Publish the work, run the checks, and decide the attempt's one outcome (GIT-R15)."""
        # The engine's report (GIT-R27): dev-org reads its criteria map and its own words for
        # the PR body (intent, what changed, reviewer's points: only from here, GIT-R13), then
        # removes the file so it is never committed.
        # The engine has committed (or ran out of budget): the work step (t-GH-851).
        task, attempt, branch, external_id = run.task, run.attempt, run.branch, run.external_id
        self._step = "work"
        report = self._read_engine_report()
        self._note_report_unread(report, task=task, attempt=attempt, external_id=external_id)
        republish = self._publish_attempt(run, engine_run.budget)
        workspace = str(self._active_dir())
        verification = hand_back_red_checks(  # a red check with time left goes back once (t-GH-1330)
            self._verify(branch=branch, external_id=external_id),
            budget=(engine_run.budget, time.monotonic() - engine_run.started),
            engine_turn=lambda prompt, left: self.engine.deliver_issue(
                task=task, attempt=attempt, mandate=prompt, budget=f"{left}s", workspace=workspace
            ),
            republish=republish,
            reverify=lambda: self._verify(branch=branch, external_id=external_id),
        )
        verified_head = self._head(branch=branch)
        self._record_checks_measured(
            task=task, attempt=attempt, external_id=external_id, verification=verification
        )
        # The one record of how this attempt ended (GIT-R15): evidence from the engine's report
        # and the JUnit results; draft flag, labels, ticks, status and last line all derive from
        # the outcome below, so they cannot disagree. A criterion not Checked, a failed check
        # (issue #251) or a budget expiry leaves a draft, never a finished-looking pull request.
        evidence = self._criterion_evidence(
            run.issue, branch=branch, report=report, verification=verification
        )
        outcome = attempt_outcome(
            evidence=evidence,
            partial_reason=engine_run.partial_reason,
            checks_failed=_checks_failed(verification),
        )
        return _Verdict(report, verification, verified_head, outcome)

    def _attempt_pr_body(self, run: AttemptRun, verdict: _Verdict) -> str:
        """The pull request's body, mended so CI's ``pr-body`` check accepts it (GIT-R13)."""
        issue_text = str(run.issue.get("body") or "")
        body = self._pr_body(
            external_id=run.external_id,
            branch=run.branch,
            title=run.title,
            report=verdict.report,
            verification=verdict.verification,
            verified_head=verdict.verified_head,
            outcome=verdict.outcome,
            budget_s=self.engine_budget_s,
            issue_body=issue_text,
        )
        # GIT-R13: a body failing CI's ``pr-body`` check never reaches GitHub, save as a draft (#1426).
        return self._mended_pr_body(
            body,
            external_id=run.external_id,
            branch=run.branch,
            title=run.title,
            verification=verdict.verification,
            verified_head=verdict.verified_head,
            outcome=verdict.outcome,
            task=run.task,
            attempt=run.attempt,
            issue_body=issue_text,
        )

    def _open_attempt_pr(self, run: AttemptRun, verdict: _Verdict) -> tuple[bool, str]:
        """Open the attempt's pull request, draft or ready, and say which it is and its number."""
        external_id, branch, title, task, attempt = (
            run.external_id,
            run.branch,
            run.title,
            run.task,
            run.attempt,
        )
        outcome = verdict.outcome
        self._wire_in = self._unwired(external_id, title, verdict.report, outcome, (branch, run.issue))
        draft, labels = outcome.draft, list(outcome.labels)
        body = self._attempt_pr_body(run, verdict)
        draft = self._opens_as_draft(draft=draft)  # dev-org's own text still failed (issue #2263)
        stop_after_merge(self.gateway, external_id, emit=self._emit, error=DeliveryError)  # issue #1409
        self._step = "opening"  # a failure from here may leave a draft open (issue #2317)
        opening = Opening(self.gateway, self.engine, self._git, self._emit, self._active_dir())  # #1453
        fields = {"actor": DEV_ORG_ACTOR, "branch": branch, "body": body, "draft": draft, "labels": labels}
        issue_text = str(run.issue.get("body") or "")
        pr_number, body = open_reviewed_pr(
            opening,
            {"task_id": task.id, "attempt_id": attempt.id, "external_id": external_id},
            {**fields, "title": self._pr_title(branch, fallback=title), "issue": f"{title}\n\n{issue_text}"},
        )
        record_actual_files(self.gateway, external_id, self._changed_paths(branch))  # issue #544
        # A passing retry turns its kept draft ready before ``pr.opened``, or ends here (issue #1158).
        require_ready(self.gateway, None if draft else self._continued_pr and pr_number, body, DeliveryError)
        self._note_kept_facts(run, verdict, draft=draft, pr_number=pr_number)
        draft_body.refresh(self.gateway, pr=pr_number, body=body, draft=draft)  # after the reason (#1272)
        self._emit_pr_opened(run, draft=draft, pr_number=pr_number)
        return draft, pr_number

    def _note_kept_facts(self, run: AttemptRun, verdict: _Verdict, *, draft: bool, pr_number: str) -> None:
        """Keep a draft's failing tests and criteria for its ending (issue #1264)."""
        if not draft:
            self._ended_facts = {}
            return
        named = verdict.report.criteria if verdict.report else {}
        at = (pr_number, verdict.verified_head, run.external_id)
        changed = self._changed_paths(run.branch)  # a draft may wait on CI
        self._ended_facts = draft_body.kept_facts(verdict.verification, verdict.outcome, named, changed, at)

    def _emit_pr_opened(self, run: AttemptRun, *, draft: bool, pr_number: str) -> None:
        """One best-effort ``pr.opened`` names branch and PR: "pick -> work -> PR" (2026-12-10)."""
        self._step = "opened"
        self._emit(
            {
                "event_type": "pr.opened",
                "task_id": run.task.id,
                "attempt_id": run.attempt.id,
                "external_id": run.external_id,
                "source": "dev-org",
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": {
                    "pr": pr_number,
                    "issue": run.external_id,
                    "branch": run.branch,
                    "attempt": self._attempt_number,
                    "draft": bool(draft),
                },
            }
        )

    def _settle_draft(self, run: AttemptRun, verdict: _Verdict, *, draft: bool, pr_number: str) -> None:
        """Keep a failed draft open, clear a passing retry's notes, or release a partial draft."""
        outcome, branch = verdict.outcome, run.branch
        kept = draft and draft_retry.stays_open(outcome.kind)  # a failed draft stays open (#942, #945)
        ended = kept and ci_budget.spent(outcome, self._git, branch, self._continued_pr, self._attempt_number)
        if kept and not ended:
            self._draft_kept = True
            draft_retry.keep_open(
                self._emit, ids=run.ids(), branch=branch, pr=pr_number, head_sha=verdict.verified_head
            )
            retry_failures.save(self._git, branch, verdict.verification, outcome)
        elif not draft and self._continued_pr:  # turned ready above, before ``pr.opened`` (issue #1158)
            retry_failures.clear(self._git, branch)
        elif draft:
            self._release_draft(run, verdict, pr_number=pr_number, ended=bool(ended))

    def _release_draft(self, run: AttemptRun, verdict: _Verdict, *, pr_number: str, ended: bool) -> None:
        """Release a draft that is not kept, and mark its issue for splitting when it ran out."""
        tag = self._release_partial_if_capable(run, pr=pr_number, head_sha=verdict.verified_head)
        released_split.mark(self.gateway, self._emit, run.ids(), tag=tag, outcome=verdict.outcome)  # #1274
        if verdict.outcome.kind == OUTCOME_PARTIAL or ended:
            self._mark_waiting_for_split(external_id=run.external_id, task=run.task, attempt=run.attempt)

    def _release_partial_if_capable(self, run: AttemptRun, *, pr: str, head_sha: str) -> str:
        """Keep a partial delivery's work and close its draft (:func:`endings.release_partial`)."""
        ending = endings.Run(run.external_id, run.task.id, run.attempt.id, self._emit)
        tag = endings.release_partial(ending, self.gateway, endings.Draft(pr, run.branch, head_sha))
        if tag:
            self._draft_released = True
        else:
            self._draft_kept = True
        return tag
