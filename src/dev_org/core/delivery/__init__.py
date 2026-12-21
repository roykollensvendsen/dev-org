"""DeliveryRunner: one live delivery from a real issue to a real PR.

This is the "full delivery loop in practice" the pilot describes: read a
real issue from the board, run a qualified engine in a local working copy,
and open a real PR once the engine has produced a commit. It binds the real
pieces together — GitHubAdapter (board + Git), an engine adapter, and
GatewayService (mandate, ownership, journal, idempotency) — instead of the
deterministic doubles.

The engine adapter owns how its engine really works (section 4.1: engines
are interchangeable). ACP engines write files but do not commit; CLI/SDK
engines commit themselves. The adapter translates "deliver this issue"
into the engine's reality and returns the commit sha, so the core never
polls git or knows the engine's internals. The runner rebases its own
branch onto main before opening the PR, and refuses to open a PR with no
commit.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core import attempt_count, draft_end, draft_retry, stranded_drafts
from dev_org.core.branches import _issue_number, delivery_branch, is_delivery_branch, issue_slug
from dev_org.core.ci_handback import stop_after_merge
from dev_org.core.delivery import endings, on_main
from dev_org.core.delivery.attempt import AttemptMixin
from dev_org.core.delivery.checks import last_check_time_from as last_check_time_from
from dev_org.core.delivery.checks import run_check as run_check
from dev_org.core.delivery.claim import AttemptClaimMixin
from dev_org.core.delivery.errors import DeliveryError
from dev_org.core.delivery.live_session import live_engine_session_from_trace
from dev_org.core.delivery.merge_event import DELIVERY_AUTHOR_EMAIL as DELIVERY_AUTHOR_EMAIL
from dev_org.core.delivery.merge_event import DELIVERY_AUTHOR_NAME as DELIVERY_AUTHOR_NAME
from dev_org.core.delivery.merge_event import pr_merged_event, review_mandate_amendment
from dev_org.core.delivery.messages import (
    TRAILER_KEYS,
    apply_delivery_trailers,
    delivery_trailers,
    message_faults,
)
from dev_org.core.delivery.ports import (
    DeliveryGateway,
    EngineAdapter,
    IssueLabelGateway,
    MergedGateway,
    PartialReleaseGateway,
    PrDraftGateway,
    PrFinalizeGateway,
    ReviewGateway,
)
from dev_org.core.delivery.pricing import ModelPrice as ModelPrice
from dev_org.core.delivery.pricing import model_price as model_price
from dev_org.core.delivery.pricing import provider_of as provider_of
from dev_org.core.delivery.scratch import SCRATCH_MIN_FREE_BYTES as SCRATCH_MIN_FREE_BYTES
from dev_org.core.delivery.scratch import SCRATCH_OWNER_FILE as SCRATCH_OWNER_FILE
from dev_org.core.delivery.scratch import SCRATCH_WARN_FRACTION as SCRATCH_WARN_FRACTION
from dev_org.core.delivery.scratch import clean_scratch as clean_scratch
from dev_org.core.delivery.scratch import directory_usage as directory_usage
from dev_org.core.delivery.scratch import scratch_pause_reason as scratch_pause_reason
from dev_org.core.delivery.scratch import scratch_warning as scratch_warning
from dev_org.core.labels import NEEDS_SPLIT_LABEL as LABEL_NEEDS_SPLIT
from dev_org.core.labels import PARTIAL_LABEL as LABEL_PARTIAL
from dev_org.core.workspace import worktrees
from dev_org.policy.engine import CREATE_PR, PUBLISH_BRANCH, PolicyEngine, Rule
from dev_org.state import forms
from dev_org.state.models import Attempt, Task

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.lifecycle import AttemptOutcome


#: The default durable root for per-delivery worktrees (ADR-DEV-020).
#: Outside /tmp and outside any repository checkout, so a delivery survives a
#: reboot and never collides with a shared workspace or another delivery's tree.
#: It is the delivery working-copy folder of DEL-R28, under the state folder
#: (``work_dir``), so an operator who backs up, moves or cleans dev-org's two
#: folders carries the working copies too — never the old ``~/.local/share``
#: third place (t-GH-698). Overridable through DEVORG_WORKTREES_ROOT so an
#: operator can choose the disk.


def default_worktrees_root() -> pathlib.Path:
    """The worktrees root to use when the caller does not supply one.

    Defaults to the delivery working-copy folder of DEL-R28,
    :func:`dev_org.state.forms.work_dir` (``~/.local/state/dev-org/work/``),
    which a generation of any version resolves to the same folder (GEN-R37).
    An operator who wants the working copies on a particular disk names a root
    outright with ``DEVORG_WORKTREES_ROOT``.
    """
    overridden = os.environ.get("DEVORG_WORKTREES_ROOT")
    return pathlib.Path(overridden) if overridden else forms.work_dir()


def default_workspace() -> pathlib.Path:
    """The shared delivery checkout to use when the caller does not supply one.

    The checkout is the base git repository every per-delivery worktree is
    created from (ADR-DEV-020). It lives as dev-org's own clone of the project
    under the repository-clones folder of DEL-R28 (:func:`dev_org.state.forms.repos_dir`,
    ``~/.local/state/dev-org/repos/dev-org``), never in ``/tmp``: on 14
    December 2026 a clean-up of ``/tmp`` removed the old checkout and every
    delivery after 10.10 ended four seconds after it started, before its
    engine, with the cause in nobody's log. A caller that manages its own
    checkout names it outright with ``--workspace`` (the ``start`` seams and
    the remote-node dispatch do); this is the default when it does not.
    """
    return forms.repos_dir() / "dev-org"


def ensure_delivery_workspace(workspace: pathlib.Path, remote: str) -> bool:
    """Make ``workspace`` a usable clone of the shared delivery checkout.

    A delivery creates its per-issue worktrees from this checkout, so a
    checkout that is missing or broken ends the delivery before the engine
    starts (t-GH-848). This repairs both so a delivery goes on instead of
    dying: a missing folder is cloned from ``remote``, and a folder that
    exists but is not a git repository is moved aside (never deleted, so
    nothing is destroyed) and a fresh clone takes its place. Returns True
    when a clone was made, False when the existing checkout was already
    usable, so the caller can record what happened in the trace. Raises
    :class:`DeliveryError` when git is unavailable or the clone fails,
    naming the cause so the caller can journal it.
    """
    git = shutil.which("git")
    if git is None:
        message = "git is not installed; the shared delivery checkout cannot be cloned"
        raise DeliveryError(message)
    if workspace.exists():
        probe = subprocess.run(  # noqa: S603 - our own literal arguments
            [git, "-C", str(workspace), "rev-parse", "--git-dir"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        if probe.returncode == 0:
            return False  # an existing git checkout is a usable clone
        # Broken: present but not a git repository (the 11.12 worktrees whose
        # git link pointed into a lost checkout). Move it aside, never delete
        # it, then clone fresh in its place.
        aside = pathlib.Path(f"{workspace}.broken-{datetime.now(UTC):%Y%m%d-%H%M%S}")
        try:
            workspace.replace(aside)
        except OSError as error:
            message = f"the broken delivery checkout cannot be moved aside: {error}"
            raise DeliveryError(message) from None
    workspace.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(  # noqa: S603 - our own literal arguments
        [git, "clone", remote, str(workspace)],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    if done.returncode != 0:
        message = f"the shared delivery checkout cannot be cloned from {remote}: {done.stderr.strip()[-200:]}"
        raise DeliveryError(message)
    return True


#: How long the engine may work before the runner gives up. Measured
#: deliveries (2026-12-02/03): S issues commit in 0-6 min, M issues take
#: 14-25 min, and a cold engine session can idle for minutes before its
#: first progress. 15 min made every M delivery a draft (partial,
#: needs:split); 30 min covers the measured M range with headroom for a
#: slow session start, so a delivery finishes instead of timing out.
ENGINE_BUDGET_S = 30 * 60


def delivery_identity() -> tuple[str, str]:
    """The name and email every delivery commit is authored and committed by."""
    return (DELIVERY_AUTHOR_NAME, DELIVERY_AUTHOR_EMAIL)


# The draft PR labels stand in dev_org.core.labels (imported above as
# LABEL_PARTIAL and LABEL_NEEDS_SPLIT, the names callers already use):
# partial says the delivery is not complete, needs:split says the work
# ran out of time and the issue must be split.

#: How long one documented project check may run before the delivery gives up.
#: Derived from measurement, never hand-tuned: the host's own suite is the thing
#: verified here, so the bound must cover the suite's latest measured duration
#: or every deliverable that grows the suite fails verification (a stranding
#: mechanism). Measured 2026-12-10: the full local ``dev-org check`` took ~736 s
#: and two deliveries timed out at exactly 600 s (t-GH-404, t-GH-432), so the
#: old fixed 600 s bound was already below the suite it was meant to gate.
#: ``30 * 60`` (1800 s) covers that measurement with margin and gives the next
#: suites room to grow. Tests mirror this derivation: the constant must never
#: fall below the recorded baseline (see tests/test_delivery.py) and a check
#: that outgrows a stricter bound still passes (t-GH-633).
VERIFY_BUDGET_S = 30 * 60

#: The legacy bound this constant replaces, kept for the regression test that
#: proves a check outgrowing it now passes (t-GH-633). The 2026-12-10 23:00
#: watch timed two deliveries out at exactly this figure; the constant is the
#: documented record of what no longer holds, so the regression has a number to
#: beat instead of a magic literal.
_LEGACY_VERIFY_BOUND_S = 600

# The partial release's bounds and the closed state now stand in endings.py.


@dataclass(frozen=True)
class DeliveryRefusal:
    """A refused delivery's full diagnosis: the error, the why, and the next step.

    This is the plain-data contract a refused delivery carries (t-GH-615). The
    best-effort loop and its views used to report a refused delivery with only
    its short ``error`` (``loop.failed: no engine key is set``), while the
    actionable ``why`` (the missing provider line / file / cause) and ``next``
    (the exact command or edit) went to a log nobody reads by default. An
    operator must get the same one-glance answer the entry already formats, so
    the three fields travel together: ``error`` is the short line, ``why`` is
    the cause (the missing provider line/file, the unnamed model), and ``next``
    is the exact command or edit that fixes it. ``external_id`` names the issue
    refused (``GH-<n>``), empty when the refusal is not about one issue (an
    unreadable board).
    """

    error: str
    why: str
    next: str
    external_id: str = ""

    def to_dict(self) -> dict[str, str]:
        """The diagnosis as a JSON-ready object, for a trace event's payload."""
        return {"error": self.error, "why": self.why, "next": self.next}


class DeliveryRefusedError(DeliveryError):
    """The delivery was refused before it ran, carrying its full diagnosis.

    Raised by the delivery entry for a refusal an operator can act on (an
    unnamed model/provider, a missing or unreadable engine platform key, a
    missing project setting, an unreadable board). The caller decides what to
    do with the refusal (ADR-DEV-012): the loop journals the three fields on
    ``loop.failed``, a one-shot command prints them and returns code 1. The
    three fields travel as :class:`DeliveryRefusal`, so a refusal is never
    reduced to its short message on the way to the trace.
    """

    def __init__(self, error: str, why: str, next: str, external_id: str = "") -> None:  # noqa: A002 - the field is named ``next`` like the trace payload
        """Bind the short error, the cause, and the next step."""
        self.refusal = DeliveryRefusal(
            error=error,
            why=why,
            next=next,
            external_id=external_id,
        )
        super().__init__(error)


class DeliveryRunner(AttemptClaimMixin, AttemptMixin):
    """Run one issue through a real engine to a real PR."""

    def __init__(  # noqa: PLR0913 - the six delivery bindings plus the worktree root, the event sink and the delivery identity
        self,
        *,
        workspace: pathlib.Path,
        gateway: DeliveryGateway,
        engine: EngineAdapter,
        engine_budget_s: int = ENGINE_BUDGET_S,
        verify_commands: tuple[str, ...] = (),
        verify_budget_s: int = VERIFY_BUDGET_S,
        last_check_time_s: int | None = None,
        worktrees_root: pathlib.Path | None = None,
        event_sink: Callable[[dict[str, object]], None] | None = None,
        engine_name: str | None = None,
        model: str | None = None,
        phase: str = "work",
        price: ModelPrice | None = None,
        now: Callable[[], datetime] | None = None,
        operator_login: str | None = None,
        scratch_root: pathlib.Path | None = None,
    ) -> None:
        """Bind the runner to the workspace, gateway, and engine.

        ``workspace`` is the shared main working copy: the git repository from
        which per-delivery worktrees are created (ADR-DEV-020). When
        ``worktrees_root`` is None the runner keeps its legacy single-workspace
        mode (each checkout happens inside ``workspace`` itself); when a root
        is supplied, each delivery runs in its own git worktree at
        ``<worktrees_root>/<branch>`` on that branch, so two deliveries never
        share a checkout and an aborted run cannot block another issue.

        The engine is required: choosing which engine to run is the caller's
        job (an adapter-selection concern), never the core's. The core only
        knows the EngineAdapter contract (section 4.1).

        ``verify_commands`` are the host project's own documented checks
        (its AGENTS.md / CI gates), chosen by the caller, that the runner
        executes on the delivery branch before opening the PR. Their result
        is measured and reported in the PR body, so "verified" is a number,
        not a claim. ``verify_budget_s`` is how long one such check may run
        before the runner gives up on it; it derives from the suite's own
        measured duration (t-GH-633) and defaults to the documented
        ``VERIFY_BUDGET_S``, so a check that outgrows the suite's strictest
        bound still completes instead of being silently timed out.
        ``last_check_time_s`` is the local checks' last measured duration,
        supplied by the caller who has the measurements (t-GH-931); the runner
        withholds ``last_check_time_s`` plus a two-minute margin from the
        engine's working budget so the checks always have wall-clock time to
        run, and keeps the documented ten-minute fallback when no measurement
        has been taken yet. ``engine_name`` and
        ``model`` are the delivery's own record of the engine and the model
        (GIT-R7): dev-org writes them as trailers onto every delivery commit
        from its own record, never from the engine's say-so.

        ``phase`` is the LOG-R34 phase the session belongs to (``work``,
        ``fix``, ``review`` or ``unstick``); it is decided by the caller, who
        owns the issue's history, and named on the session's usage record so
        the phase is always recorded. ``price`` is the price per million input
        and output tokens that held for the model at that moment, with its
        source; when omitted the runner resolves the model's price from its own
        catalogue (:func:`model_price`), so a delivery still records the price
        that held without a caller supplying one.

        ``event_sink`` is an optional best-effort writer that receives one
        trace-shaped record per delivery event the runner itself journals
        (``attempt.preserved`` when an aborted delivery's work is stashed,
        ``attempt.reused`` when the next attempt applies that stash back), so
        preservation and reuse stay observable in the follow trace. The sink
        is best-effort: it, or its absence, never changes the delivery.

        ``now`` is the program's one time source for the body's written-when
        line (GIT-R12): a test injects a fixed clock so the written line is
        deterministic, and the default is the real clock.

        ``operator_login`` is the operator's GitHub login, the one review a
        request for changes is attributed to (GIT-R28). When it is set and the
        gateway can read reviews, a changes-requested review by that login on
        this delivery's own pull request amends the next attempt's mandate
        with the review's text and its line comments, so the engine answers
        the operator on the same branch. When absent (or the gateway cannot
        read reviews), a review never changes the mandate.
        """
        self.workspace = workspace
        self.worktrees_root = worktrees_root
        self.scratch_root = scratch_root if scratch_root is not None else forms.scratch_dir()
        self._active_worktree: pathlib.Path | None = None
        self.gateway = gateway
        self.engine = engine
        self.engine_name = engine_name or "unknown"
        self.model = model or "unknown"
        self.phase = phase
        self.price = price if price is not None else model_price(model)
        #: The delivery's own session identity (GIT-R7): the ``ses-`` form
        #: dev-org writes as the ``Session`` trailer on every delivery commit
        #: and in the PR body's ``Made by:`` line. Minted once per runner, so
        #: the whole delivery — every commit it carries — shares the one
        #: session that worked on it.
        self.session_id = f"ses-{uuid.uuid4().hex[:12]}"
        self.engine_budget_s = engine_budget_s
        self.verify_commands = verify_commands
        self.verify_budget_s = verify_budget_s
        #: The local checks' last measured duration (t-GH-931): None means no
        #: measurement has been taken yet, so the engine's reserve falls back to
        #: the documented ten minutes rather than a guessed check time.
        self.last_check_time_s = last_check_time_s
        self.event_sink = event_sink
        self._now = now if now is not None else lambda: datetime.now(UTC)
        self.operator_login = operator_login
        #: Whether this delivery's catch-up had to move the branch onto origin/main
        #: because the earlier branch did not apply (t-GH-799 AC1). When true, a
        #: preserved stash of an aborted attempt is left for the person: the line
        #: of work that did not apply must not be carried onto main.
        self._started_fresh_after_conflict = False
        #: The step of the delivery this attempt has reached, so the one
        #: ``delivery.ended`` event every delivery writes names where it stopped
        #: (``started``, ``work``, ``pushed``, ``verified``, ``opened``). Updated at
        #: each checkpoint in the attempt; a delivery that fails leaves it at the
        #: last step it reached, never a claim it got further (t-GH-851).
        self._step = "started"
        #: The attempt's own ordinal for this issue (t-GH-851): how many times
        #: this issue's delivery has been attempted, so ``delivery.ended`` and the
        #: watch tell a retry from a new start. The caller names it when it knows
        #: the count (the loop); when it does not, the runner counts the prior
        #: preserved attempts it can see and defaults to one.
        self._attempt_number = 1
        #: Whether a draft this attempt opened was released (closed, work tagged)
        #: or was kept open (the gateway could not release, or the release failed),
        #: so ``delivery.ended`` says so in the same event (t-GH-851 AC1).
        self._draft_released = self._draft_kept = False
        self._ended_facts: dict[str, object] = {}  # a draft's failing tests and criteria (issue #1117)
        self._continued_pr: str | None = None  # the kept draft this attempt continues (issue #942)

    def _emit(self, record: dict[str, object]) -> None:
        """Send one trace record to the event sink, best-effort.

        A delivery event (an abort preserved, a fetch retried) is written only when a sink is
        configured; a missing or failing sink never changes the delivery (observability only).
        """
        if self.event_sink is None:
            return
        try:
            self.event_sink(record)
        except Exception:  # noqa: BLE001 - a trace write never fails the delivery
            return

    def _emit_delivery_ended(  # noqa: PLR0913 - the one event that names every ending fact (t-GH-851)
        self,
        external_id: str,
        *,
        reason: str,
        step: str,
        pr: object | None,
        attempt: Attempt,
        draft: bool = False,
        partial: bool = False,
    ) -> None:
        """Write the one ``delivery.ended`` event of an attempt (:func:`endings.emit_delivery_ended`)."""
        run = endings.Run(external_id, attempt.task_id, attempt.id, self._emit)
        ledger = self._attempt_ledger()
        state = endings.AttemptState(
            self._attempt_number, self._draft_released, self._draft_kept, self._ended_facts, ledger
        )
        ending = endings.Ending(reason, step or self._step, pr, draft, partial)
        endings.emit_delivery_ended(run, ending, state)

    def _count_prior_attempts(self, external_id: str, *, branch: str) -> int:
        """The attempt's number: every failed attempt on the issue since its last success, plus one.

        Read from the attempt ledger (issue #1139), so a kept draft's retries count up;
        when the runner cannot read it (a test double without git), the number is one.
        """
        del branch  # the ledger is keyed by issue, so every branch of it counts
        folder = self._attempt_ledger()
        return attempt_count.attempt_number(folder, external_id) if folder is not None else 1

    def _attempt_ledger(self) -> pathlib.Path | None:
        """The attempt ledger's folder, or None when git cannot name it."""
        try:
            return attempt_count.ledger_dir(self._git)
        except Exception:  # noqa: BLE001 - no ledger is an attempt numbered one
            return None

    def _review_amendment(self, branch: str) -> str:
        """The operator's request-for-changes for this delivery's PR, or empty.

        GIT-R28: when the operator's login is configured, a changes-requested
        review by that login on the delivery's own open pull request (the one
        its branch names) amends the next attempt's mandate through
        :func:`review_mandate_amendment`, so the engine answers the operator
        on the same branch. A gateway that cannot read reviews, or no review,
        or a review by someone else, amends nothing.
        """
        if not self.operator_login:
            return ""
        if not isinstance(self.gateway, ReviewGateway):
            return ""
        try:
            reviews = self.gateway.pull_request_reviews(branch=branch)
        except Exception:  # noqa: BLE001 - a review that cannot be read never stops a delivery
            return ""
        return review_mandate_amendment(reviews, operator_login=self.operator_login)

    # -- the delivery ------------------------------------------------------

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
        issue, task, attempt = self._open_attempt(external_id, attempt_id)
        branch = self._prepare_claimed(issue, task, attempt)
        # The ordinal is read once the workspace is ready, so prior preserved work is counted (t-GH-851).
        if attempt_number is None:
            self._attempt_number = self._count_prior_attempts(external_id, branch=branch)
        # A failed attempt's draft is named in its ending and put on the ready-on-CI list (issue #2317).
        try:
            result = self._run_attempt(
                external_id=external_id,
                title=task.title,
                issue=issue,
                task=task,
                attempt=attempt,
                branch=branch,
                review_amendment=self._review_amendment(branch),
            )
        except DeliveryError as error:
            note = self._end_aborted(str(error), branch=branch, task=task, attempt=attempt)
            if note:
                message = f"{error} {note}"
                raise DeliveryError(message, reason=error.reason) from None
            raise
        except BaseException as error:  # noqa: BLE001 - any crash must still self-heal
            # A dropped engine connection fails the delivery, never the loop (t-GH-623).
            reason = f"the delivery ended without a completed PR: {error}"
            self._end_aborted(reason, branch=branch, task=task, attempt=attempt)
            raise DeliveryError(reason) from None
        # Every delivery that opened a PR ends with one ``delivery.ended`` naming it (t-GH-851).
        ending = on_main.ending(result)
        draft, partial = bool(result.get("draft")), bool(result.get("partial"))
        self._emit_delivery_ended(
            external_id, **ending, pr=result.get("pr"), attempt=attempt, draft=draft, partial=partial
        )
        return result

    def _open_attempt(self, issue_id: str, attempt_id: str | None) -> tuple[dict[str, object], Task, Attempt]:
        """Read the issue and start this run's task and attempt (issue #193)."""
        issue = self.gateway.read_issue(issue_id)
        task = Task(
            id=f"t-{issue_id}",
            organization_id="o-1",
            project_id="p-1",
            external_id=issue_id,
            title=str(issue.get("title") or issue_id),
            priority="P2",
        )
        attempt = Attempt(id=attempt_id or new_attempt_id(task.id), task_id=task.id)
        self._attempt = attempt
        self._issue_number = _issue_number(issue_id)
        return issue, task, attempt

    def _prepare_claimed(self, issue: dict[str, object], task: Task, attempt: Attempt) -> str:
        """Make the workspace ready and note a kept draft; the branch, or a refusal ended at ``prepare``."""
        external_id = str(task.external_id)
        branch = self._branch_for(task, issue)
        # Aborted work is kept before any checkout (issue #1103); preserved work is reapplied (t-GH-459).
        try:
            # A retry whose PR merged or whose issue closed since the pick stops here (issue #2470).
            stop_after_merge(self.gateway, external_id, emit=self._emit, error=DeliveryError)
            self._ensure_clean_workspace(branch, task=task, attempt=attempt, external_id=external_id)
        except DeliveryError as error:  # a stop before the engine still ends in the trace (issue #1103)
            self._emit_delivery_ended(
                external_id, reason=str(error), step="prepare", pr=None, attempt=attempt
            )
            raise
        # A kept draft is continued (issue #942), closed when the branch restarted from main (issue #945).
        ids = (task.id, attempt.id, external_id)
        if self._started_fresh_after_conflict:
            draft_end.close_restarted(self.gateway, self._git, self._emit, branch=branch, ids=ids)
        self._continued_pr = draft_retry.note_continued(
            self.gateway, self._git, self._emit, branch=branch, ids=ids
        )
        return branch

    def _end_aborted(self, reason: str, *, branch: str, task: Task, attempt: Attempt) -> str:
        """Tag and stash an aborted attempt's work (t-GH-524, DEL-R8), end it; the note of what was kept."""
        external_id = str(task.external_id)
        tag_note = self._keep_partial_tag(branch=branch, external_id=external_id)
        note = self._preserve_aborted_worktree(
            branch=branch, task=task, attempt=attempt, external_id=external_id
        )
        ended = stranded_drafts.ending(self.gateway, branch, self._step)
        self._emit_delivery_ended(external_id, reason=reason, step=self._step, attempt=attempt, **ended)
        return " ".join(part for part in (tag_note, note) if part)

    def take_out_of_draft(self, *, pr: str, outcome: AttemptOutcome) -> bool:
        """Take dev-org's own pull request out of draft, when complete.

        Only dev-org's own record may do this, and only when that record
        calls the delivery complete (GIT-R20): the ``partial`` and
        ``needs:split`` labels come off in the same step, before the pull
        request is marked ready. A record that is not complete changes
        nothing -- in particular a person who cleared the draft on GitHub
        has not made the delivery complete, so this returns False and makes
        no gateway call at all.
        """
        if not outcome.may_take_out_of_draft:
            return False
        if not isinstance(self.gateway, PrDraftGateway):
            message = "the gateway cannot take a pull request out of draft"
            raise DeliveryError(message)
        self.gateway.remove_pr_labels(pr, (LABEL_PARTIAL, LABEL_NEEDS_SPLIT))
        self.gateway.mark_pr_ready(pr)
        return True

    def promote_if_green(self, *, pr: str, outcome: AttemptOutcome, checks_passed: bool) -> bool:
        """Take dev-org's draft PR out of draft when every check passes (GIT-R20).

        A delivery opened as a draft keeps its ``partial`` and ``needs:split``
        labels until two things hold together: the delivery record calls it
        complete *and* every check on the pull request has passed (the 5.12
        event's draft sat labelled partial with all checks green, and no one
        was left to release it). When both hold, the draft comes off and the
        labels come off in the same step, through :meth:`take_out_of_draft`;
        the merge itself is a separate decision (OD-GIT-2) and is not part of
        this step.
        """
        if not checks_passed:
            return False
        return self.take_out_of_draft(pr=pr, outcome=outcome)

    def finish_merged(  # noqa: PLR0913 - one explicit input per fact GIT-R17's record and comment name
        self,
        *,
        external_id: str,
        pr: str,
        branch: str,
        outcome: AttemptOutcome,
        merged_by: str = DELIVERY_AUTHOR_NAME,
        rule: str = "",
        approved_by: tuple[str, ...] = (),
        status_only: bool = False,
        emit: Callable[..., None] | None = None,
        merged_at: datetime | None = None,
    ) -> dict[str, object]:
        """Close out a PR that has merged, in GIT-R23 to R25's order (:func:`endings.finish_merged`)."""
        event = pr_merged_event(
            pr=pr, merged_by=merged_by, rule=rule, approved_by=approved_by, status_only=status_only
        )
        merge = endings.Merge(
            external_id, pr, branch, outcome, merged_by, rule, approved_by, status_only, merged_at, event
        )
        return endings.finish_merged(self.gateway, merge, remove_worktree=self._remove_worktree, emit=emit)

    def finalize_merged(self, *, external_id: str, pr: str, outcome: AttemptOutcome) -> dict[str, object]:
        """Finalize a delivery whose PR has merged (:func:`endings.finalize_merged`)."""
        return endings.finalize_merged(self.gateway, external_id=external_id, pr=pr, outcome=outcome)

    # -- the mandate -------------------------------------------------------

    def architecture_directive(self) -> str:
        """The architecture procedure added to every delivery mandate.

        This is engine-agnostic and project-agnostic: whatever repository the
        engine works in, the host project's own conventions govern, and the
        core's architecture questions apply before a boundary-crossing
        change. It lives in the core because it is a delivery-quality rule,
        not an engine fact; the adapter adds engine-specific conventions
        (such as the ACP commit directive) on top.
        """
        return (
            "\n\nFollow this repository's own architecture conventions "
            "(AGENTS.md, CONTRIBUTING, decisions/) before designing. Before a "
            "change that crosses a module or layer boundary, ask: which part "
            "owns this decision, and does the core (or the project's center) "
            "know only the contract, never how a specific engine or adapter "
            "works? Do not create a new abstraction without at least two real "
            "users. If a choice would cost more to reverse than to take, write "
            "it down as a decision record in the project's decisions/ before "
            "building on it. Never edit the shared changelog file in a "
            "delivery: it converges on main by the operator's hand (GIT-R25)."
        )

    # -- git plumbing ------------------------------------------------------

    def _apply_delivery_identity(self) -> None:
        """Configure this tree's git identity to dev-org's (GIT-R9)."""
        worktrees.apply_delivery_identity(self._git, delivery_identity())


def make_policy() -> PolicyEngine:
    """A policy that lets a worker push its branch and open a PR (the delivery's mandate)."""
    rules = [Rule(action, "allow", roles=frozenset({"worker"})) for action in (CREATE_PR, PUBLISH_BRANCH)]
    return PolicyEngine(version="1.0", rules=rules)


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


__all__ = [
    "LABEL_NEEDS_SPLIT",
    "LABEL_PARTIAL",
    "TRAILER_KEYS",
    "VERIFY_BUDGET_S",
    "DeliveryError",
    "DeliveryGateway",
    "DeliveryRunner",
    "EngineAdapter",
    "IssueLabelGateway",
    "MergedGateway",
    "PartialReleaseGateway",
    "PrDraftGateway",
    "PrFinalizeGateway",
    "ReviewGateway",
    "apply_delivery_trailers",
    "default_worktrees_root",
    "delivery_branch",
    "delivery_identity",
    "delivery_trailers",
    "is_delivery_branch",
    "issue_slug",
    "live_engine_session_from_trace",
    "make_policy",
    "message_faults",
    "new_attempt_id",
    "pr_merged_event",
    "review_mandate_amendment",
]
