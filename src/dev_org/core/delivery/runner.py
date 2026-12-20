"""One attempt of a delivery, from a clean workspace to a pull request (issue #2225).

The runner's claim (:mod:`dev_org.core.delivery.claim`) hands the claimed
delivery to :meth:`AttemptRunMixin._deliver_claimed`: it reads the issue,
readies the workspace, runs :meth:`AttemptRunMixin._run_attempt` and writes
the one ``delivery.ended`` event however the attempt ends. The attempt runs
the engine, rebases, checks the commits, verifies and opens the pull request.
``DeliveryRunner`` mixes this in, the way it mixes in the checks and the body.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING

from dev_org.agents.protocol import DeliveryPartialError, EngineError, ModelUnknownError
from dev_org.core import ci_budget, draft_body, draft_end, draft_retry, released_split, retry_failures
from dev_org.core.actual_files import record as record_actual_files
from dev_org.core.branches import _issue_number
from dev_org.core.checks_handback import hand_back_red_checks
from dev_org.core.ci_handback import stop_after_merge
from dev_org.core.delivery import messages as msg
from dev_org.core.delivery.errors import DeliveryError
from dev_org.core.delivery.generators import rewrite_generated
from dev_org.core.delivery.open_pr import Opening, open_reviewed_pr
from dev_org.core.draft_promote import require_ready
from dev_org.core.lifecycle import OUTCOME_PARTIAL, attempt_outcome
from dev_org.core.module_scope import module_brief, refuse_strays
from dev_org.core.workspace import rebase
from dev_org.state.models import Attempt, Task

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Mapping

    from dev_org.core.delivery.engine_report import EngineReport
    from dev_org.core.delivery.ports import DeliveryGateway, EngineAdapter
    from dev_org.core.lifecycle import AttemptOutcome, CriterionEvidence

#: dev-org's own identity, the actor under which dev-org opens every pull
#: request it makes (GIT-R10). The GitHub App's bot account is the author on
#: the platform; this is the identity dev-org records and the title and body
#: never name a maker's mark on top of it.
DEV_ORG_ACTOR = "dev-org"


def new_attempt_id(task_id: str) -> str:
    """A fresh, distinct run identity for one attempt of a task (issue #193).

    Distinct from the task id and from any earlier attempt of the same issue
    (the random suffix is minted per run), so a retry or a restart each get
    their own stable identity and their own attributable history. The task
    prefix keeps the id readable in the work view and the transcript selector;
    the random part is what keeps it from ever colliding, even for two tasks
    with the same external issue number in different projects.
    """
    return f"a-{task_id}-{uuid.uuid4().hex[:10]}"


class AttemptRunMixin:
    """Run one claimed attempt to its pull request, mixed into ``DeliveryRunner``."""

    if TYPE_CHECKING:
        gateway: DeliveryGateway
        engine: EngineAdapter
        engine_budget_s: int
        _attempt: Attempt
        _issue_number: str
        _attempt_number: int
        _step: str
        _started_fresh_after_conflict: bool
        _continued_pr: str | None
        _draft_kept: bool
        _ended_facts: dict[str, object]
        _wire_in: str | None
        # The runner's steps with many fields, named by their result alone.
        _ensure_clean_workspace: Callable[..., None]
        _emit_delivery_ended: Callable[..., None]
        _preserve_aborted_worktree: Callable[..., str]
        _emit_engine_error: Callable[..., None]
        _pr_body: Callable[..., str]
        _mended_pr_body: Callable[..., str]
        _release_partial_if_capable: Callable[..., str]
        architecture_directive: Callable[[], str]

        def _emit(self, record: dict[str, object]) -> None: ...
        def _git(self, *args: str) -> str: ...
        def _active_dir(self) -> pathlib.Path: ...
        def _branch_for(self, task: Task, issue: dict[str, object]) -> str: ...
        def _count_prior_attempts(self, external_id: str, *, branch: str) -> int: ...
        def _review_amendment(self, branch: str) -> str: ...
        def _keep_partial_tag(self, *, branch: str, external_id: str) -> str: ...
        def _engine_work_budget_s(self) -> int: ...
        def _record_checks_time_reserve(self, *, task: Task, attempt: Attempt, external_id: str) -> None: ...
        def _record_session_usage(self, *, task: Task, attempt: Attempt, external_id: str) -> None: ...
        def _read_engine_report(self) -> EngineReport | None: ...
        def _note_report_unread(
            self, report: EngineReport | None, *, task: Task, attempt: Attempt, external_id: str
        ) -> None: ...
        def _rebase_host(self) -> rebase.RebaseHost: ...
        def _history(self) -> msg.HistoryTools: ...
        def _changed_paths(self, branch: str) -> list[str]: ...
        def _retrail(self, branch: str) -> None: ...
        def _mending(self, *, task: Task, attempt: Attempt, budget: int, branch: str) -> msg.Mending: ...
        def _push(self, *, branch: str) -> None: ...
        def _verify(self, *, branch: str, external_id: str = ...) -> dict[str, object]: ...
        def _head(self, *, branch: str) -> str: ...
        def _record_checks_measured(
            self, *, task: Task, attempt: Attempt, external_id: str, verification: dict[str, object]
        ) -> None: ...
        def _criterion_evidence(
            self,
            issue: dict[str, object],
            *,
            branch: str,
            report: EngineReport | None,
            verification: dict[str, object],
        ) -> tuple[CriterionEvidence, ...]: ...
        def _unwired(
            self,
            external_id: str,
            title: str,
            report: EngineReport | None,
            outcome: AttemptOutcome,
            where: tuple[str, Mapping[str, object]] | None = ...,
        ) -> str | None: ...
        def _opens_as_draft(self, *, draft: bool) -> bool: ...
        def _pr_title(self, branch: str, *, fallback: str) -> str: ...
        def _mark_waiting_for_split(self, *, external_id: str, task: Task, attempt: Attempt) -> None: ...

    def _deliver_claimed(
        self,
        *,
        external_id: str,
        attempt_id: str | None = None,
        attempt_number: int | None = None,
    ) -> dict[str, object]:
        """Deliver one issue: read it, run the engine, open the PR.

        Returns a summary: the task, the branch, the PR number, and the
        commit the engine made. Raises DeliveryError when the engine made
        no commit within the budget (nothing is opened then).

        Every way the delivery can end writes exactly one ``delivery.ended``
        event (t-GH-851): the step it stopped at, the reason in plain words,
        the attempt number, and the issue and the pull request number (or
        that none was opened). A draft this attempt closed or kept says so in
        that same event, so the watch and ``dev-org status`` tell a retry
        from a new start and a delivery that gave up from one that opened a
        PR.

        ``attempt_id`` is this run's own identity, distinct from the task id
        and from any earlier attempt of the same issue (issue #193). When the
        caller supplies one (the delivery entry records the same id in the
        session-start trace), every event the engine journals is attributed
        to that run and a later retry or restart cannot mix its history with
        this one. When omitted, the runner mints a fresh identity itself.

        ``attempt_number`` is the attempt's ordinal for this issue, so
        ``delivery.ended`` can tell a retry from a new start; when the caller
        omits it the runner counts the prior preserved attempts it can see
        and defaults to one.
        """
        if attempt_number is not None:
            self._attempt_number = attempt_number
        issue = self.gateway.read_issue(external_id)
        title = str(issue.get("title") or external_id)
        task = Task(
            id=f"t-{external_id}",
            organization_id="o-1",
            project_id="p-1",
            external_id=external_id,
            title=title,
            priority="P2",
        )
        attempt = Attempt(id=attempt_id or new_attempt_id(task.id), task_id=task.id)
        self._attempt = attempt
        self._issue_number = _issue_number(external_id)

        branch = self._branch_for(task, issue)
        # Aborted work is kept before any checkout (issue #1103); preserved work is reapplied (t-GH-459).
        try:
            self._ensure_clean_workspace(branch, task=task, attempt=attempt, external_id=external_id)
        except DeliveryError as error:  # a stop before the engine still ends in the trace (issue #1103)
            reason, step = str(error), "prepare"
            self._emit_delivery_ended(external_id, reason=reason, step=step, pr=None, attempt=attempt)
            raise
        # A kept draft is continued (issue #942), closed when the branch restarted from main (issue #945).
        ids = (task.id, attempt.id, external_id)
        if self._started_fresh_after_conflict:
            draft_end.close_restarted(self.gateway, self._git, self._emit, branch=branch, ids=ids)
        continued = draft_retry.note_continued(self.gateway, self._git, self._emit, branch=branch, ids=ids)
        self._continued_pr = continued
        # The attempt's ordinal, read once the workspace is ready, so the count of prior preserved
        # work (kept branches and stashes the runner can see) is accurate (t-GH-851).
        if attempt_number is None:
            self._attempt_number = self._count_prior_attempts(external_id, branch=branch)
        # The attempt runs below. When it ends without a completed PR and
        # leaves uncommitted work in its own worktree, the runner preserves
        # that work and removes the tree, so an aborted delivery never blocks
        # the night (t-GH-524). It runs only as this attempt exits, so a live
        # delivery is never touched; a partial delivery is carried as a draft
        # PR. Preserved work is stashed under the issue and time (DEL-R8).
        try:
            result = self._run_attempt(
                external_id=external_id,
                title=title,
                issue=issue,
                task=task,
                attempt=attempt,
                branch=branch,
                review_amendment=self._review_amendment(branch),
            )
        except DeliveryError as error:
            reason = str(error)
            tag_note = self._keep_partial_tag(branch=branch, external_id=external_id)
            note = self._preserve_aborted_worktree(
                branch=branch, task=task, attempt=attempt, external_id=external_id
            )
            self._emit_delivery_ended(external_id, reason=reason, step=self._step, pr=None, attempt=attempt)
            note = " ".join(part for part in (tag_note, note) if part)
            if note:
                message = f"{error} {note}"
                raise DeliveryError(message, reason=error.reason) from None
            raise
        except BaseException as error:  # noqa: BLE001 - any crash must still self-heal
            # A dropped engine connection is a delivery failure, never a loop
            # killer (t-GH-623): the engine channel closed mid-work or at
            # completion surfaces here (a ConnectionError is not an EngineError),
            # the abort's work is preserved and its tree removed just like any
            # crash, and the delivery is re-raised as a plain DeliveryError so
            # the loop journals ``loop.failed`` and leaves the issue on the board.
            reason = f"the delivery ended without a completed PR: {error}"
            self._keep_partial_tag(branch=branch, external_id=external_id)
            self._preserve_aborted_worktree(
                branch=branch, task=task, attempt=attempt, external_id=external_id
            )
            self._emit_delivery_ended(external_id, reason=reason, step=self._step, pr=None, attempt=attempt)
            raise DeliveryError(reason) from None
        # Every delivery that opened a PR ends with one ``delivery.ended`` naming the PR, the draft state
        # and the attempt (t-GH-851); ``pr.opened`` repeats them, this is the ending line the watch reads.
        self._emit_delivery_ended(
            external_id,
            reason="opened a pull request" if not result.get("draft") else "opened a draft pull request",
            step="opened",
            pr=result.get("pr"),
            attempt=attempt,
            draft=bool(result.get("draft")),
            partial=bool(result.get("partial")),
        )
        return result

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
        catch_up()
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
        verify_failed = False
        raw_results = verification.get("results", [])
        if isinstance(raw_results, list):
            verify_failed = any(isinstance(raw, dict) and not raw.get("passed") for raw in raw_results)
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
        draft = self._opens_as_draft(draft=draft)  # only a path in the intent was left (issue #1426)
        stop_after_merge(self.gateway, external_id, emit=self._emit, error=DeliveryError)  # issue #1409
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
