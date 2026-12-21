"""One delivery attempt, from the engine's run to the opened pull request (issue #2326).

``DeliveryRunner._deliver_claimed`` wraps each attempt with its aborted-work
self-heal; the attempt itself runs the engine, rebases, verifies and opens the
pull request. :class:`AttemptMixin` holds that attempt, unchanged, next to the
steps it calls in ``attempt_steps.py``, so the runner's own file stays under
the 800-line limit (MOD-R1 to MOD-R6, ADR-DEV-036). ``DeliveryRunner``
inherits it the way it inherits the other step mixins.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING

from dev_org.agents.protocol import DeliveryPartialError, EngineError, ModelUnknownError
from dev_org.core import (
    ci_budget,
    draft_body,
    draft_retry,
    released_split,
    retry_failures,
)
from dev_org.core.actual_files import record as record_actual_files
from dev_org.core.checks_handback import hand_back_red_checks
from dev_org.core.ci_handback import stop_after_merge
from dev_org.core.delivery import endings, on_main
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
from dev_org.core.lifecycle import OUTCOME_PARTIAL, attempt_outcome
from dev_org.core.module_scope import module_brief, refuse_strays
from dev_org.core.workspace import rebase

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.state.models import Attempt, Task

__all__ = ["AttemptMixin"]


def _a_check_failed(verification: dict[str, object]) -> bool:
    """True when any of the local checks' results did not pass."""
    raw_results = verification.get("results", [])
    if not isinstance(raw_results, list):
        return False
    return any(isinstance(raw, dict) and not raw.get("passed") for raw in raw_results)


class AttemptMixin(AttemptStepsMixin, ChecksMixin, PrBodyMixin, WorkspaceStepsMixin, GitStepsMixin):
    """One attempt of a delivery: engine, rebase, checks, and the pull request (issue #2326)."""

    if TYPE_CHECKING:
        engine_budget_s: int
        _step: str
        _attempt_number: int
        _draft_released: bool
        _draft_kept: bool
        _ended_facts: dict[str, object]
        _continued_pr: str | None
        architecture_directive: Callable[[], str]  # the runner's mandate procedure

    def _run_attempt(  # noqa: PLR0913, PLR0915 - the attempt's five delivery fields plus the branch and the review amendment
        self,
        *,
        external_id: str,
        title: str,
        issue: dict[str, object],
        task: Task,
        attempt: Attempt,
        branch: str,
        review_amendment: str = "",
    ) -> dict[str, object]:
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
        partial_reason = ""
        try:
            body = str(issue.get("body") or "")
            directive = self.architecture_directive() + module_brief(issue, self._active_dir())
            # A continued draft's prompt names what failed last time (issue #944).
            mandate = f"{body}{directive}{retry_failures.note(self._git, branch, self._continued_pr)}"
            if review_amendment:
                mandate = f"{mandate}\n\n{review_amendment}"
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
        # The engine's report (GIT-R27): dev-org reads its criteria map and its own words for
        # the PR body (intent, what changed, reviewer's points: only from here, GIT-R13), then
        # removes the file so it is never committed.
        # The engine has committed (or ran out of budget): the work step (t-GH-851).
        self._step = "work"
        report = self._read_engine_report()
        self._note_report_unread(report, task=task, attempt=attempt, external_id=external_id)
        host = self._rebase_host()  # main may have moved: rebase now and after a hand-back fix (#2152, #1075)
        catch_up = partial(
            rebase.rebase_onto_main, host, branch=branch, task=task, attempt=attempt, budget=engine_budget
        )
        before = self._head(branch=branch)
        catch_up()
        # A finished engine's branch with nothing ahead of main closes its issue, never asks for a PR
        # (issue #2335); a run cut short keeps its draft path.
        facts = on_main.Branch(
            external_id, branch, before, str(issue.get("body") or ""), cut_short=partial_reason
        )
        if (ended_on_main := on_main.end_on_main(self._git, self.gateway, facts)) is not None:
            self._step = on_main.ON_MAIN
            return {"task_id": task.id, "commit": commit, **ended_on_main}
        # Changelog edits out (t-GH-868), strays refused (#1029), trailers on (GIT-R7, GIT-R3).
        msg.expunge_changelog_edits(self._history(), branch)
        refuse_strays(issue, self._changed_paths(branch), error=DeliveryError)
        workspace = self._active_dir()
        (regenerate := partial(rewrite_generated, workspace, self._git))()  # stale generated blocks (#2164)
        self._retrail(branch)
        # A message fault goes back to the engine once (issue #943); only one that survives stops here.
        mending = self._mending(task=task, attempt=attempt, budget=engine_budget, branch=branch)
        msg.mend_delivery_messages(self._history(), branch, mending)
        self._push(branch=branch)
        republish = (catch_up, regenerate, partial(self._retrail, branch), partial(self._push, branch=branch))
        verification = hand_back_red_checks(  # a red check with time left goes back once (t-GH-1330)
            self._verify(branch=branch, external_id=external_id),
            budget=(engine_budget, time.monotonic() - engine_started),
            engine_turn=lambda prompt, left: self.engine.deliver_issue(
                task=task, attempt=attempt, mandate=prompt, budget=f"{left}s", workspace=str(workspace)
            ),
            republish=republish,
            reverify=lambda: self._verify(branch=branch, external_id=external_id),
        )
        verified_head = self._head(branch=branch)
        self._record_checks_measured(
            task=task, attempt=attempt, external_id=external_id, verification=verification
        )
        # A partial delivery, or a failed check (issue #251), is always a draft.
        verify_failed = _a_check_failed(verification)
        # The one record of how this attempt ended (GIT-R15): evidence from the engine's report
        # and the JUnit results; draft flag, labels, ticks, status and last line all derive from
        # the outcome below, so they cannot disagree. A criterion not Checked, a failed check
        # or a budget expiry leaves a draft, never a finished-looking pull request.
        evidence = self._criterion_evidence(issue, branch=branch, report=report, verification=verification)
        outcome = attempt_outcome(
            evidence=evidence,
            partial_reason=partial_reason,
            checks_failed=verify_failed,
        )
        self._wire_in = self._unwired(external_id, title, report, outcome, (branch, issue))  # #1454, #1532
        draft, labels = outcome.draft, list(outcome.labels)
        body = self._pr_body(
            external_id=external_id,
            branch=branch,
            title=title,
            report=report,
            verification=verification,
            verified_head=verified_head,
            outcome=outcome,
            budget_s=self.engine_budget_s,
            issue_body=(issue_text := str(issue.get("body") or "")),
        )
        # GIT-R13: a body failing CI's ``pr-body`` check never reaches GitHub, save as a draft (#1426).
        body = self._mended_pr_body(
            body,
            external_id=external_id,
            branch=branch,
            title=title,
            verification=verification,
            verified_head=verified_head,
            outcome=outcome,
            task=task,
            attempt=attempt,
            issue_body=issue_text,
        )
        draft = self._opens_as_draft(draft=draft)  # dev-org's own text still failed (issue #2263)
        stop_after_merge(self.gateway, external_id, emit=self._emit, error=DeliveryError)  # issue #1409
        self._step = "opening"  # a failure from here may leave a draft open (issue #2317)
        opening = Opening(self.gateway, self.engine, self._git, self._emit, self._active_dir())  # #1453
        fields = {"actor": DEV_ORG_ACTOR, "branch": branch, "body": body, "draft": draft, "labels": labels}
        pr_number, body = open_reviewed_pr(
            opening,
            {"task_id": task.id, "attempt_id": attempt.id, "external_id": external_id},
            {**fields, "title": self._pr_title(branch, fallback=title), "issue": f"{title}\n\n{issue_text}"},
        )
        record_actual_files(self.gateway, external_id, self._changed_paths(branch))  # issue #544
        # A passing retry turns its kept draft ready before ``pr.opened``, or ends here (issue #1158).
        require_ready(self.gateway, None if draft else self._continued_pr and pr_number, body, DeliveryError)
        at, named = (pr_number, verified_head, external_id), report.criteria if report else {}  # issue #1264
        changed = self._changed_paths(branch) if draft else []  # a draft may wait on CI
        self._ended_facts = draft_body.kept_facts(verification, outcome, named, changed, at) if draft else {}
        draft_body.refresh(self.gateway, pr=pr_number, body=body, draft=draft)  # after the reason (#1272)
        # One best-effort ``pr.opened`` names branch and PR: "pick -> work -> PR" (2026-12-10).
        self._step = "opened"
        self._emit(
            {
                "event_type": "pr.opened",
                "task_id": task.id,
                "attempt_id": attempt.id,
                "external_id": external_id,
                "source": "dev-org",
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": {
                    "pr": pr_number,
                    "issue": external_id,
                    "branch": branch,
                    "attempt": self._attempt_number,
                    "draft": bool(draft),
                },
            }
        )
        kept = draft and draft_retry.stays_open(outcome.kind)  # a failed draft stays open (#942, #945)
        ended = kept and ci_budget.spent(outcome, self._git, branch, self._continued_pr, self._attempt_number)
        ids = (task.id, attempt.id, external_id)
        if kept and not ended:
            self._draft_kept = True
            draft_retry.keep_open(self._emit, ids=ids, branch=branch, pr=pr_number, head_sha=verified_head)
            retry_failures.save(self._git, branch, verification, outcome)
        elif not draft and self._continued_pr:  # turned ready above, before ``pr.opened`` (issue #1158)
            retry_failures.clear(self._git, branch)
        elif draft:
            tag = self._release_partial_if_capable(
                external_id=external_id,
                pr=pr_number,
                branch=branch,
                head_sha=verified_head,
                task=task,
                attempt=attempt,
            )
            released_split.mark(self.gateway, self._emit, ids, tag=tag, outcome=outcome)  # issue #1274
            if outcome.kind == OUTCOME_PARTIAL or ended:
                self._mark_waiting_for_split(
                    external_id=external_id,
                    task=task,
                    attempt=attempt,
                )
        return {
            "task_id": task.id,
            "external_id": external_id,
            "branch": branch,
            "commit": commit,
            "verified_head": verified_head,
            "pr": pr_number,
            "partial": bool(partial_reason),
            "draft": bool(draft),
            "outcome": outcome.kind,
            "complete": outcome.complete,
        }

    def _release_partial_if_capable(  # noqa: PLR0913 - the release's five facts plus the run identity
        self,
        *,
        external_id: str,
        pr: str,
        branch: str,
        head_sha: str,
        task: Task,
        attempt: Attempt,
    ) -> str:
        """Keep a partial delivery's work and close its draft (:func:`endings.release_partial`)."""
        run = endings.Run(external_id, task.id, attempt.id, self._emit)
        tag = endings.release_partial(run, self.gateway, endings.Draft(pr, branch, head_sha))
        if tag:
            self._draft_released = True
        else:
            self._draft_kept = True
        return tag
