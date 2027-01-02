"""One delivery attempt, from the engine's run to the opened pull request (issue #2326).

``DeliveryRunner._deliver_claimed`` wraps each attempt with its aborted-work
self-heal; the attempt itself runs the engine, rebases, verifies and opens the
pull request. :class:`AttemptMixin` holds that attempt next to the steps it
calls in ``attempt_steps.py``, so the runner's own file stays under the
800-line limit (MOD-R1 to MOD-R6, ADR-DEV-036). ``DeliveryRunner`` inherits it
the way it inherits the other step mixins. The attempt reads as a short list
of named steps, each a method below it (issue #2352).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts import retry_failures
from dev_org.core.delivery.checks.actual_files_record import record as record_actual_files
from dev_org.core.delivery.checks.checks_handback import (
    Room,
    hand_back_red_checks,
    red_check_decision,
    room_at_red,
)
from dev_org.core.delivery.checks.lint_first import LINT_FIRST_EVENT, lint_first
from dev_org.core.delivery.failures import provider_refusal
from dev_org.core.delivery.steps.delivery import (
    check_tests,
    collect_first,
    endings,
    history_rewrite,
    late_checks,
    lint_step,
    on_main,
)
from dev_org.core.delivery.steps.delivery.attempt_steps import AttemptStepsMixin
from dev_org.core.delivery.steps.delivery.checks import ChecksMixin
from dev_org.core.delivery.steps.delivery.closing_report import engine_closing
from dev_org.core.delivery.steps.delivery.criteria_change import reread_note
from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.core.delivery.steps.delivery.generators import rewrite_generated
from dev_org.core.delivery.steps.delivery.git_steps import GitStepsMixin
from dev_org.core.delivery.steps.delivery.open_pr import Opening, open_reviewed_pr
from dev_org.core.delivery.steps.delivery.pr_body import (
    PrBodyMixin,
    PrBodyWriter,
    PrFacts,
    _checks_passed,
    rewrite_body,
)
from dev_org.core.delivery.steps.delivery.workspace import DEV_ORG_ACTOR, WorkspaceStepsMixin
from dev_org.core.delivery.workspace.workspace import rebase
from dev_org.core.merge.ci import ci_budget
from dev_org.core.merge.ci.ci_handback import stop_after_merge
from dev_org.core.merge.drafts import draft_body, draft_retry
from dev_org.core.merge.drafts.draft_promote import require_ready
from dev_org.core.merge.gate.comments import operator_comments
from dev_org.core.merge.gate.comments.out_of_draft import ChecksRun
from dev_org.core.observe.quality.quality.folder_size import full_folder_note
from dev_org.core.plan.modules.module_scope import module_brief, refuse_strays
from dev_org.model.board.lifecycle import OUTCOME_COMPLETE, OUTCOME_PARTIAL, attempt_outcome
from dev_org.model.contracts.adapter_contracts.engine import (
    DeliveryPartialError,
    EngineError,
    ModelUnknownError,
)
from dev_org.model.results.red_runs import waits_for_main
from dev_org.model.slices import released_split
from dev_org.model.slices.slice_parser import parse_issue, try_command

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.core.delivery.steps.delivery.engine_report import EngineReport
    from dev_org.foundation.state.models import Attempt, Task
    from dev_org.model.board.lifecycle import AttemptOutcome

__all__ = ["AttemptMixin"]


def _a_check_failed(verification: dict[str, object]) -> bool:
    """True when any local check that ran did not pass; a late delivery's skipped one did not run (#3265)."""
    raw_results = verification.get("results", [])
    if not isinstance(raw_results, list) or waits_for_main(verification):  # main's red is not ours (#4491)
        return False
    return any(
        isinstance(raw, dict) and not raw.get("passed") and not raw.get("skipped") for raw in raw_results
    )


def _checks_failure(verification: dict[str, object]) -> dict[str, object]:
    """The failed local check and its tests, or nothing when the checks passed (issue #4791)."""
    if not _a_check_failed(verification):
        return {}
    return draft_body.checks_failure(verification)


def _local_checks_run(verification: dict[str, object], at: datetime) -> ChecksRun:
    """The local checks as the ``out-of-draft`` comment names them (GIT-R20)."""
    if waits_for_main(verification):
        return ChecksRun("Local checks", at, "failed only on tests that fail on main too")
    return ChecksRun("Local checks", at, "passed" if _checks_passed(verification) else "not all run")


@dataclass
class _Run:
    """What one attempt knows about itself, filled in as its steps run."""

    external_id: str
    title: str
    issue: dict[str, object]
    task: Task
    attempt: Attempt
    branch: str
    budget: int = 0
    started: float = 0.0
    commit: str = ""
    cut_short: str = ""
    #: When the engine stopped at its deadline; None for an engine that ended in time.
    cut_short_at: float | None = None
    #: The engine's split of the rest, from its report, for a time-out's note (issue #6521).
    split_answer: dict[str, object] | None = None

    @property
    def issue_text(self) -> str:
        """The issue's body, empty when it has none."""
        return str(self.issue.get("body") or "")


@dataclass
class _Verified:
    """The local checks' result, the head they ran on and when they ended."""

    verification: dict[str, object]
    head: str
    at: datetime


@dataclass
class _Ending:
    """How the attempt ends: its outcome, draft flag, labels and pull request body."""

    outcome: AttemptOutcome
    draft: bool
    labels: list[str]
    body: str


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
        operator_login: str | None  # whose comments reach the engine (BOARD-R12)
        architecture_directive: Callable[[], str]  # the runner's mandate procedure

    def _run_attempt(  # noqa: PLR0913 - the attempt's five delivery fields plus the branch and the review amendment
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
        run = _Run(external_id, title, issue, task, attempt, branch)
        self._run_engine(run, review_amendment)
        # The engine has committed (or ran out of budget): the work step (t-GH-851).
        self._step = "work"
        report = self._read_engine_report()
        self._note_report_unread(report, task=task, attempt=attempt, external_id=external_id)
        run.split_answer = report.split if report is not None else None
        catch_up, ended_on_main = self._catch_up_with_main(run, report)
        if ended_on_main is not None:
            self._step = on_main.ON_MAIN
            return {"task_id": task.id, "commit": run.commit, **ended_on_main}
        verified = self._publish_and_verify(run, catch_up)
        ending = self._ending(run, report, verified)
        pr_number = self._open_pull_request(run, report, verified, ending)
        self._emit_pr_opened(run, pr_number, draft=ending.draft)
        self._settle_draft(run, ending, pr_number, verified)
        return {
            "task_id": task.id,
            "external_id": external_id,
            "branch": branch,
            "commit": run.commit,
            "verified_head": verified.head,
            "pr": pr_number,
            "partial": bool(run.cut_short),
            "draft": bool(ending.draft),
            "outcome": ending.outcome.kind,
            "complete": ending.outcome.complete,
            # The failed local check and its tests, so the loop sees one failing alike (issue #4791).
            **_checks_failure(verified.verification),
        }

    def _mandate(self, run: _Run, review_amendment: str) -> str:
        """The engine's mandate: the issue, the architecture brief, last time's failures, a review."""
        directive = self.architecture_directive()
        root = self._active_dir()
        directive += module_brief(run.issue, root)
        # A folder already at its most entries is named before the engine adds a file there (issue #6593).
        directive += full_folder_note(parse_issue(run.issue_text).expected_files, root)
        # A continued draft's prompt names what failed last time (issue #944).
        mandate = (
            f"{run.issue_text}{self._operator_comments(run)}{directive}"
            f"{retry_failures.note(self._git, run.branch, self._continued_pr)}"
        )
        if not review_amendment:
            return mandate
        return f"{mandate}\n\n{review_amendment}"

    def _operator_comments(self, run: _Run) -> str:
        """The operator's comments for the mandate; each stranger's is recorded as left out (BOARD-R12)."""
        comments = operator_comments.read_comments(self.gateway, run.external_id, self.operator_login)
        ids = {"task_id": run.task.id, "attempt_id": run.attempt.id, "external_id": run.external_id}
        for record in operator_comments.left_out_records(comments, ids=ids, when=self._now().isoformat()):
            self._emit(record)
        return operator_comments.mandate_part(comments)

    def _run_engine(self, run: _Run, review_amendment: str) -> None:
        """Run the engine once, noting its commit, or end the attempt on an engine error."""
        task, attempt, external_id = run.task, run.attempt, run.external_id
        try:
            mandate = self._mandate(run, review_amendment)
            # The engine's budget leaves the local checks their measured time plus a margin (t-GH-931).
            self._expect_tests(branch=run.branch, expected_files=parse_issue(run.issue_text).expected_files)
            run.budget, run.started = self._engine_work_budget_s(), time.monotonic()
            self._record_checks_time_reserve(task=task, attempt=attempt, external_id=external_id)
            run.commit = self.engine.deliver_issue(
                task=task,
                attempt=attempt,
                mandate=mandate,
                budget=f"{run.budget}s",
                workspace=str(self._active_dir()),
            )
        except DeliveryPartialError as cut_short:  # not ``partial``: functools.partial is used below
            run.commit, run.cut_short, run.cut_short_at = cut_short.commit, cut_short.reason, time.monotonic()
        except ModelUnknownError as error:
            # Only the operator can name another model: the attempt ends as stopped (DEL-R53),
            # never retrying the engine's default (DEL-R41).
            self._emit_engine_error(error, task=task, attempt=attempt, external_id=external_id)
            raise provider_refusal.ProviderRefusedError(provider_refusal.unknown_model(str(error))) from None
        except EngineError as error:
            self._emit_engine_error(error, task=task, attempt=attempt, external_id=external_id)
            refusal = provider_refusal.provider_refusal(str(error))
            if refusal is not None:  # no credit or a refused key: stopped, never failed (DEL-R20)
                raise provider_refusal.ProviderRefusedError(refusal) from None
            message = f"the engine could not deliver: {error}"
            raise DeliveryError(message) from None
        finally:
            # One ``session.usage`` record per engine session, however it ended (LOG-R24): the
            # usage the engine reported, its phase (LOG-R34) and its model's price with its source.
            # A failed session still spent tokens; a record lacking tokens or price keeps an
            # unknown cost. The write is best-effort and never changes the delivery.
            self._record_session_usage(task=task, attempt=attempt, external_id=external_id)

    def _catch_up_with_main(
        self, run: _Run, report: EngineReport | None
    ) -> tuple[Callable[[], object], dict[str, object] | None]:
        """Rebase onto main, and end here when nothing is left ahead of it (issue #2335)."""
        host = self._rebase_host()  # main may have moved: rebase now and after a hand-back fix (#2152, #1075)
        catch_up = partial(
            rebase.rebase_onto_main,
            host,
            branch=run.branch,
            task=run.task,
            attempt=run.attempt,
            budget=run.budget,
        )
        before = self._head(branch=run.branch)
        catch_up()
        # A finished engine's branch with nothing ahead of main closes its issue, never asks for a PR
        # (issue #2335); a run cut short keeps its draft path, and one that did nothing fails (issue #2818).
        facts = on_main.Branch(
            run.external_id, run.branch, before, run.issue_text, cut_short=run.cut_short, report=report
        )
        return catch_up, on_main.end_on_main(self._git, self.gateway, facts)

    def _publish_and_verify(self, run: _Run, catch_up: Callable[[], object]) -> _Verified:
        """Clean the branch's history, push it, and run the local checks with one hand-back."""
        branch, task, attempt = run.branch, run.task, run.attempt
        # Changelog edits out (t-GH-868), strays refused (#1029), trailers on (GIT-R7, GIT-R3).
        history_rewrite.expunge_changelog_edits(self._history(), branch)
        refuse_strays(run.issue, self._changed_paths(branch), error=DeliveryError)
        workspace = self._active_dir()
        (regenerate := partial(rewrite_generated, workspace, self._git))()  # stale generated blocks (#2164)
        self._retrail(branch)
        # A message fault goes back to the engine once (issue #943); only one that survives stops here.
        mending = self._mending(task=task, attempt=attempt, budget=run.budget, branch=branch)
        history_rewrite.mend_delivery_messages(self._history(), branch, mending)
        # A redelivery never pushes a suite that fails to collect again (issue #5528).
        env = self._check_environment(attempt.id, None)
        collect_first.refuse_broken_collection(self._continued_pr, self.check_runner, workspace, env)
        self._push(branch=branch)
        republish = (catch_up, regenerate, partial(self._retrail, branch), partial(self._push, branch=branch))
        linted = self._lint_first(run, env, republish)  # seconds of lint before 414 s of checks (issue #6329)
        checks_started = time.monotonic()
        # A lint turn was priced to leave the full checks their time, so they still start (issue #6329).
        self._late_at = max(self._late_point(run), checks_started if linted else 0.0)
        self._ends_at = run.started + self.engine_budget_s
        verify = partial(
            self._verify,
            branch=branch,
            external_id=run.external_id,
            try_it=try_command(run.issue_text),
            attempt_id=attempt.id,
        )
        first = verify()
        now = time.monotonic()
        # Room counts the delivery's own budget, keeping the checks' re-run time (t-GH-2491),
        # and ends the turn and its re-run before the late cutoff (issue #5121).
        late_s = self._late_at - run.started
        room = Room(self.engine_budget_s, now - run.started, now - checks_started, late_s=late_s)
        # Known failing tests make the re-run those tests alone (issue #3246).
        room = room_at_red(first, room, check_tests.durations(workspace))
        self._note_handback(run, red_check_decision(first, room))
        verification = hand_back_red_checks(  # a red check with time left goes back once (t-GH-1330)
            first,
            budget=room,
            engine_turn=lambda prompt, left: self.engine.deliver_issue(
                task=task, attempt=attempt, mandate=prompt, budget=f"{left}s", workspace=str(workspace)
            ),
            republish=republish,
            reverify=partial(verify, only_tests=room.narrowed_to),
        )
        verified = _Verified(verification, self._head(branch=branch), self._now())
        self._record_checks_measured(
            task=task, attempt=attempt, external_id=run.external_id, verification=verification
        )
        return verified

    def _lint_first(self, run: _Run, env: dict[str, str], republish: Sequence[Callable[[], object]]) -> bool:
        """Lint the changed files before the full checks, a failure going back once; whether a turn ran."""
        workspace = self._active_dir()
        gates = lint_step.changed_gates(self.lint_for, self._git, run.branch, workspace)
        box = lint_step.LintBox(self.check_runner, workspace, env, self.verify_budget_s)
        checks_s = self.last_check_time_s or self.verify_budget_s  # the full checks still to run
        clock = lint_step.Clock(self.engine_budget_s, run.started, checks_s)
        decided = lint_first(
            gates,
            run=box.run,
            room=clock.room,
            engine_turn=partial(self._engine_turn, run),
            republish=republish,
        )
        if decided is not None:
            self._emit(self._event(run, LINT_FIRST_EVENT, decided))
        return bool(decided and decided["given"])

    def _engine_turn(self, run: _Run, prompt: str, left: int) -> object:
        """One more engine turn on this attempt's workspace, with ``left`` seconds."""
        return self.engine.deliver_issue(
            task=run.task,
            attempt=run.attempt,
            mandate=prompt,
            budget=f"{left}s",
            workspace=str(self._active_dir()),
        )

    def _late_point(self, run: _Run) -> float:
        """When the delivery counts as late (issue #3265).

        An attempt cut short at its engine deadline keeps the time its engine
        was not given, which was held back for the checks (issue #5910).
        """
        return late_checks.late_at(
            run.started,
            self.engine_budget_s,
            cut_short_at=run.cut_short_at,
            reserve_s=self.engine_budget_s - run.budget,
        )

    def _note_handback(self, run: _Run, decided: dict[str, object] | None) -> None:
        """Journal whether a red check went back to the engine, and why (t-GH-2491)."""
        if decided is not None:
            self._emit(self._event(run, "delivery.checks_handback", decided))

    @staticmethod
    def _event(run: _Run, event_type: str, payload: dict[str, object]) -> dict[str, object]:
        """A trace record of this attempt, from dev-org, at this moment."""
        return {
            "event_type": event_type,
            "task_id": run.task.id,
            "attempt_id": run.attempt.id,
            "external_id": run.external_id,
            "source": "dev-org",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": payload,
        }

    def _ending(self, run: _Run, report: EngineReport | None, verified: _Verified) -> _Ending:
        """The one record of how this attempt ended (GIT-R15), and the pull request body it gives."""
        # A partial delivery, or a failed check (issue #251), is always a draft. Evidence comes from
        # the engine's report and the JUnit results; draft flag, labels, ticks, status and last line
        # all derive from the outcome, so they cannot disagree. A criterion not Checked, a failed
        # check or a budget expiry leaves a draft, never a finished-looking pull request.
        verification = verified.verification
        verify_failed = _a_check_failed(verification)
        evidence = self._criterion_evidence(
            run.issue, branch=run.branch, report=report, verification=verification
        )
        outcome = attempt_outcome(
            evidence=evidence,
            partial_reason=run.cut_short,
            checks_failed=verify_failed,
        )
        self._wire_in = self._unwired(
            run.external_id, run.title, report, outcome, (run.branch, run.issue)
        )  # #1454, #1532
        facts = PrFacts(
            external_id=run.external_id,
            branch=run.branch,
            title=run.title,
            verification=verification,
            verified_head=verified.head,
            outcome=outcome,
            issue_body=run.issue_text,
            closing=engine_closing(self.engine),  # the engine's last message (issue #3760)
            fix_proof=self._prove_fix(
                branch=run.branch, title=run.title, ids=(run.task.id, run.attempt.id, run.external_id)
            ),
            usage=tuple(self._attempt_usage(run.attempt.id)),  # what the engine claimed (DEL-R43)
            criteria_note=self._criteria_note(run),  # the criteria as the issue reads now (BOARD-R42)
        )
        body = self._pr_body(facts, report=report, budget_s=self.engine_budget_s)
        # GIT-R13: a body failing CI's ``pr-body`` check never reaches GitHub, save as a draft (#1426).
        body = self._mended_pr_body(body, facts, task=run.task, attempt=run.attempt)
        draft = self._opens_as_draft(draft=outcome.draft)  # dev-org's own text still failed (issue #2263)
        return _Ending(outcome, draft, list(outcome.labels), body)

    def _criteria_note(self, run: _Run) -> str:
        """Read the issue again and say whether its criteria changed since the attempt started."""
        return reread_note(
            self.gateway, run.external_id, run.issue_text, attempt=self._attempt_number, now=self._now()
        )

    def _open_pull_request(
        self, run: _Run, report: EngineReport | None, verified: _Verified, ending: _Ending
    ) -> str:
        """Open the pull request, record its files, and leave its body final."""
        branch, external_id, draft = run.branch, run.external_id, ending.draft
        stop_after_merge(self.gateway, external_id, emit=self._emit, error=DeliveryError)  # issue #1409
        self._step = "opening"  # a failure from here may leave a draft open (issue #2317)
        opening = Opening(self.gateway, self.engine, self._git, self._emit, self._active_dir())  # #1453
        fields = {
            "actor": DEV_ORG_ACTOR,
            "branch": branch,
            "body": ending.body,
            "draft": draft,
            "labels": ending.labels,
        }
        pr_number: str
        pr_number, body = open_reviewed_pr(
            opening,
            {"task_id": run.task.id, "attempt_id": run.attempt.id, "external_id": external_id},
            {
                **fields,
                "title": self._pr_title(branch, fallback=run.title),
                "issue": f"{run.title}\n\n{run.issue_text}",
            },
        )
        record_actual_files(self.gateway, external_id, self._changed_paths(branch))  # issue #544
        # A passing retry turns its kept draft ready before ``pr.opened``, or ends here (issue #1158).
        checks = _local_checks_run(verified.verification, verified.at)
        kept = None if draft else self._continued_pr and pr_number
        require_ready(self.gateway, kept, body, DeliveryError, checks)
        self._ended_facts = self._draft_facts(run, report, verified, ending, pr_number)
        # Every push writes the body from the newest record, unless it says the same (GIT-R17).
        if not isinstance(self.gateway, PrBodyWriter):
            draft_body.refresh(self.gateway, pr=pr_number, body=body, draft=draft)  # after the reason (#1272)
        else:
            written = draft_body.waiting_status(body, pr=pr_number) if draft else body
            rewrite_body(self.gateway, pr=str(pr_number), body=written)
        return pr_number

    def _draft_facts(
        self, run: _Run, report: EngineReport | None, verified: _Verified, ending: _Ending, pr_number: str
    ) -> dict[str, object]:
        """What a draft keeps for its next try (issue #1264), with whether its checks passed (DEL-R12).

        A ready pull request keeps nothing.
        """
        if not ending.draft:
            return {}
        at, named = (pr_number, verified.head, run.external_id), report.criteria if report else {}
        changed = self._changed_paths(run.branch)  # a draft may wait on CI
        facts = draft_body.kept_facts(verified.verification, ending.outcome, named, changed, at)
        return facts | {"checks": endings.checks_verdict(verified.verification)}

    def _emit_pr_opened(self, run: _Run, pr_number: str, *, draft: bool) -> None:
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

    def _settle_draft(self, run: _Run, ending: _Ending, pr_number: str, verified: _Verified) -> None:
        """Keep a failed draft open, clear a passing retry, or release a draft for a split.

        A complete delivery is a draft only for its body's faults (issue #2263), so it is never
        released for a split, whatever the attempt budget says (issue #3868).
        """
        outcome, draft = ending.outcome, ending.draft
        kept = draft and draft_retry.stays_open(outcome.kind)  # a failed draft stays open (#942, #945)
        ended = kept and ci_budget.spent(
            outcome, self._git, run.branch, self._continued_pr, self._attempt_number
        )
        if (draft and outcome.kind == OUTCOME_COMPLETE) or (kept and not ended):
            self._keep_draft(run, outcome, pr_number, verified)
            return
        if not draft and self._continued_pr:  # turned ready before ``pr.opened`` (issue #1158)
            retry_failures.clear(self._git, run.branch)
            return
        if draft:
            self._release_for_split(run, outcome, pr_number, verified.head, ended=bool(ended))

    def _keep_draft(self, run: _Run, outcome: AttemptOutcome, pr_number: str, verified: _Verified) -> None:
        """Leave the draft open for its retry, with what failed kept for the next try."""
        self._draft_kept = True
        ids = (run.task.id, run.attempt.id, run.external_id)
        draft_retry.keep_open(self._emit, ids=ids, branch=run.branch, pr=pr_number, head_sha=verified.head)
        retry_failures.save(self._git, run.branch, verified.verification, outcome)

    def _release_for_split(
        self, run: _Run, outcome: AttemptOutcome, pr_number: str, head: str, *, ended: bool
    ) -> None:
        """Release a draft's work under a tag, and ask for a split when it was cut short."""
        tag = self._release_partial_if_capable(
            external_id=run.external_id,
            pr=pr_number,
            branch=run.branch,
            head_sha=head,
            task=run.task,
            attempt=run.attempt,
        )
        ids = (run.task.id, run.attempt.id, run.external_id)
        released_split.mark(self.gateway, self._emit, ids, tag=tag, outcome=outcome)  # issue #1274
        if outcome.kind == OUTCOME_PARTIAL or ended:
            self._mark_waiting_for_split(
                external_id=run.external_id,
                task=run.task,
                attempt=run.attempt,
            )
        if run.cut_short:  # out of time: the split note of BOARD-R28 step 4 (issue #6521)
            self._write_split_note(run, outcome, pr_number)

    def _write_split_note(self, run: _Run, outcome: AttemptOutcome, pr_number: str) -> None:
        """Write the time-out's ``split`` note on the issue (:func:`endings.write_split_note`)."""
        ended = endings.Run(run.external_id, run.task.id, run.attempt.id, self._emit)
        note = endings.SplitNote(outcome, run.split_answer, pr_number, self._attempt_number)
        endings.write_split_note(ended, self.gateway, note)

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
