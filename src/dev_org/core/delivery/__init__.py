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
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from functools import partial
from typing import TYPE_CHECKING

from dev_org.core import (
    aborted_work,
    attempt_count,
    live_sessions,
)
from dev_org.core import fetch_retry as fr
from dev_org.core import processes as proc
from dev_org.core.branches import _branch_slug, delivery_branch, is_delivery_branch, issue_slug
from dev_org.core.delivery import endings, git_auth
from dev_org.core.delivery import evidence as evidence_reading
from dev_org.core.delivery import messages as msg
from dev_org.core.delivery.checks import ChecksMixin
from dev_org.core.delivery.checks import last_check_time_from as last_check_time_from
from dev_org.core.delivery.checks import run_check as run_check
from dev_org.core.delivery.claim import AttemptClaimMixin
from dev_org.core.delivery.errors import DeliveryError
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
from dev_org.core.delivery.pr_body import PrBodyMixin
from dev_org.core.delivery.publish_check import authorize_push
from dev_org.core.delivery.runner import DEV_ORG_ACTOR as DEV_ORG_ACTOR
from dev_org.core.delivery.runner import AttemptRunMixin
from dev_org.core.delivery.runner import new_attempt_id as new_attempt_id
from dev_org.core.delivery.scratch import SCRATCH_MIN_FREE_BYTES as SCRATCH_MIN_FREE_BYTES
from dev_org.core.delivery.scratch import SCRATCH_OWNER_FILE as SCRATCH_OWNER_FILE
from dev_org.core.delivery.scratch import SCRATCH_WARN_FRACTION as SCRATCH_WARN_FRACTION
from dev_org.core.delivery.scratch import clean_scratch as clean_scratch
from dev_org.core.delivery.scratch import directory_usage as directory_usage
from dev_org.core.delivery.scratch import scratch_pause_reason as scratch_pause_reason
from dev_org.core.delivery.scratch import scratch_warning as scratch_warning
from dev_org.core.delivery.session_model import read_session_usage, session_model
from dev_org.core.engine_error import engine_error_record as error_record
from dev_org.core.labels import NEEDS_SPLIT_LABEL as LABEL_NEEDS_SPLIT
from dev_org.core.labels import PARTIAL_LABEL as LABEL_PARTIAL
from dev_org.core.refactor_evidence import only_moves
from dev_org.core.workspace import preserve, rebase, worktrees
from dev_org.policy.engine import CREATE_PR, PUBLISH_BRANCH, PolicyEngine, Rule
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.core.delivery.engine_report import EngineReport
    from dev_org.core.lifecycle import AttemptOutcome, CriterionEvidence
    from dev_org.state.models import Attempt, Task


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

#: The GitHub identity every delivery commit and every merge carries
#: (GIT-R9, GIT-R21). dev-org is a GitHub App installation whose token
#: performs the push and the merge; the commits it creates must carry the
#: same identity, never whatever ``user.name``/``user.email`` the host
#: machine happens to have configured (an operator shell, for example).
DELIVERY_AUTHOR_NAME = "dev-org"
DELIVERY_AUTHOR_EMAIL = "dev-org@users.noreply.github.com"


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
class ModelPrice:
    """The price per million input and output tokens for one model (LOG-R34).

    The price is a per-million-token rate in one currency, and ``source``
    names where the price came from, so a later price change never rewrites
    an old cost: the record keeps the price that held when its session ran.
    A part that was not known is ``None`` (unknown, never 0).
    """

    currency: str
    price_per_million_in: Decimal | None
    price_per_million_out: Decimal | None
    source: str


#: The one price catalogue the delivery knows today: the model dev-org runs
#: on and its peers, read from models.dev's engy sheet (the provider's own
#: published rates) on 2026-12-13. ``source`` is what each record keeps, so
#: a later re-read with new prices never rewrites an old cost (LOG-R34). A
#: model the catalogue does not name has no price, and its cost reads unknown.
_MODEL_PRICES: dict[str, ModelPrice] = {
    "engy/deepseek-v4-flash-0731": ModelPrice(
        currency="USD",
        price_per_million_in=Decimal("0.045"),
        price_per_million_out=Decimal("0.09"),
        source="built-in catalogue (models.dev engy), read 2026-12-13",
    ),
    "engy/deepseek-v4.1-flash": ModelPrice(
        currency="USD",
        price_per_million_in=Decimal("0.06"),
        price_per_million_out=Decimal("0.24"),
        source="built-in catalogue (models.dev engy), read 2026-12-13",
    ),
    "engy/deepseek-v4.1-flash-1017": ModelPrice(
        currency="USD",
        price_per_million_in=Decimal("0.06"),
        price_per_million_out=Decimal("0.24"),
        source="built-in catalogue (models.dev engy), read 2026-12-13",
    ),
}


def model_price(model: str | None) -> ModelPrice | None:
    """The price that holds for ``model`` in the built-in catalogue, or None.

    The model is matched on its whole ``provider/model`` id, so two providers
    serving the same underlying model can keep different prices. A model the
    catalogue does not name has no price the delivery can vouch for: its cost
    reads unknown, never 0 (LOG-R34).
    """
    if not model:
        return None
    return _MODEL_PRICES.get(model)


def provider_of(model: str | None) -> str | None:
    """The provider of a ``provider/model`` id (``engy/deepseek...`` -> ``engy``).

    A provider-less model is ``None``, so the usage record's provider reads
    unknown rather than an invented word (LOG-R6).
    """
    if not model or "/" not in model:
        return None
    return model.split("/", 1)[0]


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


class DeliveryRunner(AttemptRunMixin, AttemptClaimMixin, ChecksMixin, PrBodyMixin):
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

    def _emit_engine_error(self, error: Exception, *, task: Task, attempt: Attempt, external_id: str) -> None:
        """Journal one ``session.engine_error`` for a failed engine call (LOG-R25), best-effort."""
        run = {"task_id": task.id, "attempt_id": attempt.id, "external_id": external_id}
        run["occurred_at"] = self._now().isoformat()
        self._emit(error_record(error, model=self.model, provider=provider_of(self.model), envelope=run))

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

    def _record_session_usage(self, *, task: Task, attempt: Attempt, external_id: str) -> None:
        """Journal one ``session.usage`` record for the session that just ended.

        One record per engine session (LOG-R24): the tokens its adapter reported, its phase,
        and the price per million tokens in and out that held for its model, with the price's
        source (LOG-R34). What the engine did not report stays unknown, never 0. The record
        goes through the best-effort sink, so a logging failure never changes the delivery (A28).
        """
        usage = read_session_usage(self.engine)  # a usage read never fails the delivery
        self.model = session_model(usage, self.model)  # the model the session ran on (issue #1445)
        tokens_in = _usage_part(usage, "tokens_in")
        tokens_out = _usage_part(usage, "tokens_out")
        latency_ms = _usage_part(usage, "latency_ms")
        request_id = found if isinstance(found := getattr(usage, "request_id", None), str) else None
        tokens_per_s = None
        if latency_ms is not None and latency_ms > 0 and tokens_in is not None and tokens_out is not None:
            seconds = Decimal(latency_ms) / 1000
            total = tokens_in + tokens_out
            tokens_per_s = int((Decimal(total) / seconds).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        price = self.price
        price_in = (
            str(price.price_per_million_in)
            if price is not None and price.price_per_million_in is not None
            else None
        )
        price_out = (
            str(price.price_per_million_out)
            if price is not None and price.price_per_million_out is not None
            else None
        )
        price_source: str | None = price.source if price is not None else None
        price_currency: str | None = price.currency if price is not None else None
        payload: dict[str, object] = {
            "model": self.model,
            "provider": provider_of(self.model),
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "tokens_per_s": tokens_per_s,
            "latency_ms": latency_ms,
            "request_id": request_id,
            "retries": _usage_part(usage, "retries"),  # calls retried before they worked (t-GH-834)
            "phase": self.phase,
            "price_per_million_in": price_in,
            "price_per_million_out": price_out,
            "price_source": price_source,
            "price_currency": price_currency,
        }
        self._emit(
            {
                "event_type": "session.usage",
                "task_id": task.id,
                "attempt_id": attempt.id,
                "external_id": external_id,
                "source": "dev-org",
                "occurred_at": self._now().isoformat(),
                "payload": payload,
            }
        )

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

    def _mark_waiting_for_split(self, *, external_id: str, task: Task, attempt: Attempt) -> None:
        """Mark a timed-out issue ``needs:split`` (:func:`endings.mark_waiting_for_split`)."""
        run = endings.Run(external_id, task.id, attempt.id, self._emit)
        endings.mark_waiting_for_split(run, self.gateway)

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

    def _read_engine_report(self) -> EngineReport | None:
        """The engine's report (GIT-R27), or None for no report; see ``evidence_reading``."""
        return evidence_reading.read_engine_report(self._active_dir())

    def _note_report_unread(
        self, report: EngineReport | None, *, task: Task, attempt: Attempt, external_id: str
    ) -> None:
        """Name in the trace each report field of a shape dev-org cannot read (issue #1431)."""
        evidence_reading.note_report_unread(report, ids=(task.id, attempt.id, external_id), emit=self._emit)

    def _criterion_evidence(
        self,
        issue: dict[str, object],
        *,
        branch: str,
        report: EngineReport | None,
        verification: dict[str, object],
    ) -> tuple[CriterionEvidence, ...]:
        """One evidence line per criterion of the issue (GIT-R14); see ``evidence_reading``."""
        head = evidence_reading.BranchHead(
            git=self._git,
            name=branch,
            test_changed=lambda test: self._test_changed_on_branch(branch, test) or self._only_moves(branch),
        )
        junit = evidence_reading.read_junit_results(self._active_dir())
        return evidence_reading.criterion_evidence_lines(
            issue, report=report, verification=verification, junit=junit, head=head
        )

    def _only_moves(self, branch: str) -> bool:
        """Whether the branch only moves code, so unchanged tests are its proof (t-GH-1086)."""
        base = "origin/main" if self._git("remote").strip() else "main"
        try:
            return only_moves(self._git("log", "--format=%s", f"{base}..{branch}"))
        except DeliveryError:
            return False

    def _test_changed_on_branch(self, branch: str, nodeid: str) -> bool:
        """Whether the branch's diff changes a line inside ``<path>::<test>`` (GIT-R27)."""
        path, sep, test_ref = nodeid.partition("::")
        test_name = test_ref.rsplit("::", 1)[-1].strip() if sep else ""
        if not path or not test_name:
            return False
        base = "origin/main" if self._git("remote").strip() else "main"
        try:
            diff = self._git("diff", "--unified=0", f"{base}...{branch}", "--", path)
        except DeliveryError:
            return False
        test_range = evidence_reading.named_test_range(self._active_dir() / path, test_name)
        if test_range is None:
            return False
        start, end = test_range
        return any(
            not (range_end < start or range_start > end)
            for range_start, range_end in evidence_reading.changed_line_ranges(diff)
        )

    def _ensure_clean_workspace(
        self,
        branch: str,
        *,
        task: Task | None = None,
        attempt: Attempt | None = None,
        external_id: str | None = None,
    ) -> None:
        """Prepare the working tree a delivery runs in for ``branch``.

        When the runner has a ``worktrees_root`` (ADR-DEV-020) it ensures a
        dedicated git worktree ``<worktrees_root>/<branch>`` exists on that
        branch and routes this delivery's git and engine operations into it.
        Otherwise it keeps the legacy single-workspace mode and checks the
        shared ``workspace`` out onto the branch.

        Either way the delivery base is the exact ``origin/main`` revision
        that will be rebased onto (issue #173): a stale local main would let
        the engine build against old code and then conflict on rebase. The
        unfinished-work guard runs *before* any checkout or reset, so a
        tracked edit on an existing delivery branch is never erased (issue
        #176): aborted work is reported, not silently discarded. A new
        branch is created directly from the fetched ``origin/main`` rather
        than by resetting local main, which would destroy uncommitted
        changes.

        An issue whose earlier attempt ended by starting again from main is
        held for an hour (t-GH-799 AC3): the hold runs before the worktree
        is created, so a re-pick within the hour refuses without touching
        any checkout, and nothing lingers behind.

        In worktree mode, after the fresh tree exists and the guard has
        passed, any work a previous aborted attempt of the same issue
        preserved is reapplied back into the tree (t-GH-459): the new
        session builds on what the earlier one already did instead of
        starting from origin/main. The reapply is skipped when this
        delivery's catch-up just started the branch again from main (the
        earlier branch did not apply): that line of work is kept on its kept
        branch, never carried onto main. ``task``, ``attempt`` and
        ``external_id`` give that event its run identity. The order itself
        lives in :func:`dev_org.core.workspace.worktrees.ensure_clean_workspace`.
        """
        worktree_mode = self.worktrees_root is not None
        reapply = None
        if worktree_mode and task is not None and attempt is not None and external_id is not None:
            reapply = partial(
                self._reapply_preserved_work,
                branch=branch,
                task=task,
                attempt=attempt,
                external_id=external_id,
            )
        steps = worktrees.PrepareSteps(
            hold=partial(
                rebase.refuse_while_held, self._rebase_host(), branch=branch, external_id=external_id
            ),
            checkout=partial(
                self._ensure_worktree if worktree_mode else self._ensure_shared_workspace, branch
            ),
            catch_up=partial(
                rebase.catch_up_with_main,
                self._rebase_host(),
                branch=branch,
                task=task,
                attempt=attempt,
                external_id=external_id,
            ),
            identity=self._apply_delivery_identity,
            started_fresh=lambda: self._started_fresh_after_conflict,
            reapply=reapply,
        )
        worktrees.ensure_clean_workspace(steps)

    def _checkout(self) -> worktrees.Checkout:
        """The shared checkout and this runner's git binding, for the workspace functions."""
        return worktrees.Checkout(self.workspace, self._git_at, self._emit)

    def _worktree_setup(self, root: pathlib.Path) -> worktrees.WorktreeSetup:
        def activate(tree: pathlib.Path) -> None:
            self._active_worktree = tree

        owner = getattr(self, "_attempt", None)
        return worktrees.WorktreeSetup(root, self._check_no_aborted_work, activate, self._claims_dir, owner)

    def _ensure_shared_workspace(self, branch: str) -> None:
        """Legacy single-workspace prep: check ``workspace`` out onto ``branch``."""
        worktrees.ensure_shared_workspace(
            self._checkout(), branch, git=self._git, guard=self._check_no_aborted_work
        )

    def _ensure_worktree(self, branch: str) -> None:
        """Create or reuse the delivery's own git worktree for ``branch`` (ADR-DEV-020)."""
        if self.worktrees_root is None:  # unreachable from the caller; mypy narrowing
            return
        worktrees.ensure_worktree(self._checkout(), self._worktree_setup(self.worktrees_root), branch)

    def _clear_stale_branch_holder(self, *, branch: str, target: pathlib.Path, listed: str) -> None:
        """Remove a worktree that checks out ``branch`` elsewhere, when it is safe (issue #726)."""
        worktrees.clear_stale_branch_holder(self._checkout(), branch=branch, target=target, listed=listed)

    def _release_or_refuse_held_branch(self, *, holder: pathlib.Path, branch: str, locked: bool) -> None:
        """Release a stale branch-holder worktree, or refuse when it is in use."""
        worktrees.release_or_refuse_held_branch(self._checkout(), holder=holder, branch=branch, locked=locked)

    @staticmethod
    def _refuse_held_branch(holder: pathlib.Path, branch: str, *, why: str) -> None:
        """Refuse a delivery whose branch a live working folder holds."""
        worktrees.refuse_held_branch(holder, branch, why=why)

    def _apply_delivery_identity(self) -> None:
        """Configure this tree's git identity to dev-org's (GIT-R9)."""
        worktrees.apply_delivery_identity(self._git, delivery_identity())

    def _remove_worktree(self, branch: str) -> None:
        """Remove the delivery's worktree after its PR merges or the issue is abandoned.

        The folder is moved aside under ``keep/``, never destroyed, and a
        worktree with uncommitted work is refused (t-GH-873). Idempotent.
        """
        if self.worktrees_root is None:
            return
        if worktrees.remove_worktree(
            self._checkout(), self._worktree_setup(self.worktrees_root), branch, git=self._git
        ):
            self._active_worktree = None

    def _preserve_aborted_worktree(
        self, *, branch: str, task: Task, attempt: Attempt, external_id: str
    ) -> str:
        """Keep an aborted attempt's uncommitted work as a stash and remove its tree (t-GH-459).

        Runs only when this attempt ended without a PR, in worktree mode;
        the steps live in :mod:`dev_org.core.workspace.preserve`.
        """
        if self.worktrees_root is None or self._active_worktree is None:
            return ""
        worktree = self.worktrees_root / branch
        if not preserve.worktree_listed(self._git_at, workspace=self.workspace, worktree=worktree):
            self._active_worktree = None
            return ""
        self._active_worktree = worktree
        note = preserve.preserve_dirty_tree(
            self._git, workspace=self.workspace, branch=branch, external_id=external_id
        )
        if note:
            run = preserve.Run(task, attempt, external_id, branch)
            self._emit(preserve.run_event("attempt.preserved", run, label=note))
        self._remove_worktree(branch)
        return note

    def _reapply_preserved_work(self, *, branch: str, task: Task, attempt: Attempt, external_id: str) -> None:
        """Bring an earlier aborted attempt's preserved work into this tree, once (t-GH-524)."""
        stash = preserve.reapply_preserved_work(self._git, branch=branch, external_id=external_id)
        if stash is not None:
            run = preserve.Run(task, attempt, external_id, branch)
            self._emit(preserve.run_event("attempt.reused", run, label=stash))

    def _check_no_aborted_work(self, branch: str) -> None:
        """Keep an aborted delivery's uncommitted work in a stash, clean the tree, go on.

        A refusal here repeated on every attempt (issue #1103), so the work is
        stashed under the issue and time and the trace names how to restore it.
        """
        attempt: Attempt | None = getattr(self, "_attempt", None)
        task_id, attempt_id = (attempt.task_id, attempt.id) if attempt else ("", "")
        issue = self._guard_claim(task_id.removeprefix("t-") or branch, attempt_id)  # issue #1178
        where = {"branch": branch, "issue": issue}
        kept = aborted_work.keep(self._git, workspace=self.workspace, error=DeliveryError, **where)
        if kept is not None:
            self._emit(aborted_work.kept_event(kept, task_id=task_id, attempt_id=attempt_id, **where))

    def _rebase_host(self) -> rebase.RebaseHost:
        """The git, journal and clock the rebase steps of ``workspace.rebase`` use (issue #2115)."""
        return rebase.RebaseHost(
            workspace=self.workspace,
            gateway=self.gateway,
            engine=self.engine,
            engine_budget_s=self.engine_budget_s,
            git=self._git,
            emit=self._emit,
            now=self._now,
            git_bin=self._git_bin,
            active_dir=self._active_dir,
            mark_fresh=self._mark_started_fresh,
        )

    def _mark_started_fresh(self) -> None:
        """Record that the branch did not catch up and starts again from main (t-GH-799)."""
        self._started_fresh_after_conflict = True

    def _push(self, *, branch: str) -> None:
        """Push the branch to origin so the PR has a head.

        A local working copy with no remote (a test) skips the push: the
        git double records the PR by branch alone. dev-org pushes only a
        branch it would have named itself (GIT-R2): a branch that does not
        match GIT-E8 is someone else's and is never pushed; the policy decides too (#272).
        """
        if not is_delivery_branch(branch):
            message = (
                f"refusing to push {branch!r}: it is not a delivery branch of "
                "the pattern dev-org names its own deliveries with (GIT-E8)"
            )
            raise DeliveryError(message)
        if not self._git("remote").strip():
            return
        authorize_push(self.gateway, actor=DEV_ORG_ACTOR, branch=branch)
        listed = self._git("ls-remote", "origin", f"refs/heads/{branch}").split()
        if not listed:
            self._git("push", "-u", "origin", branch)
            return
        old = listed[0]
        local = self._git("rev-parse", branch).strip()
        fr.git_fetch(self._git, self._emit, "-q", "origin", f"refs/heads/{branch}", lock=self.workspace)
        ancestor = subprocess.run(  # noqa: S603 - git with our own arguments
            [self._git_bin(), "merge-base", "--is-ancestor", old, local],
            cwd=self._active_dir(),
            capture_output=True,
            check=False,
        )
        if ancestor.returncode != 0:
            # An earlier attempt left a branch of the same name that this
            # attempt did not grow from, so a plain push is refused and the
            # delivery ended with nothing to show (14 December). dev-org owns
            # the branch: it keeps the old tip under a tag, then replaces it. The
            # tip's id in the name keeps two replacements in one second apart.
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            self._git("push", "origin", f"{old}:refs/tags/replaced/{branch}/{stamp}-{old[:8]}")
        self._git("push", "-u", f"--force-with-lease=refs/heads/{branch}:{old}", "origin", branch)

    def _head(self, *, branch: str) -> str:
        """The branch's head commit after the rebase and push (issue #168).

        This is the verified, published head that the PR must record: the
        engine's reported commit may have been rewritten by the rebase onto
        main, so the evidence against the PR is the branch's actual HEAD, in
        the workspace that has the branch checked out.
        """
        return self._git("rev-parse", branch).strip()

    def _history(self) -> msg.HistoryTools:
        """The runner's git, working tree and trace, for the history rewrites (issue #1977)."""
        return msg.HistoryTools(git=self._git, git_bin=self._git_bin, cwd=self._active_dir, emit=self._emit)

    def _retrail(self, branch: str) -> None:
        """Write the delivery trailers (GIT-R7) from the runner's own record onto the branch."""
        trailers = delivery_trailers(
            issue=self._issue_number,
            attempt=self._attempt.id,
            engine=self.engine_name,
            model=self.model,
            session=self.session_id,
        )
        ids = {"task_id": self._attempt.task_id, "attempt_id": self._attempt.id}
        msg.ensure_delivery_trailers(self._history(), branch, trailers=trailers, ids=ids)

    def _mending(self, *, task: Task, attempt: Attempt, budget: int, branch: str) -> msg.Mending:
        """One engine turn to rewrite refused messages, then the trailers again (issue #943)."""
        where = str(self._active_dir())
        turn = partial(
            self.engine.deliver_issue, task=task, attempt=attempt, budget=f"{budget}s", workspace=where
        )
        retrail = partial(self._retrail, branch)
        return msg.Mending(task, attempt, engine_turn=lambda mandate: turn(mandate=mandate), retrail=retrail)

    def _keep_partial_tag(self, *, branch: str, external_id: str) -> str:
        """Tag the branch's committed work under ``partial/`` before its tree goes (issue #943).

        Every stop removes the delivery's working copy; a commit only the
        removed tree pointed at would be lost but for a person's hand. The
        tag lives in the shared repository and, best-effort, on origin. A
        branch with no commits of its own needs no tag; returns a note, or "".
        """
        try:
            base = "origin/main" if self._git_at(self.workspace, "remote").strip() else "main"
            ahead = self._git_at(self.workspace, "rev-list", "--count", f"{base}..{branch}").strip()
            if not ahead or int(ahead) == 0:
                return ""
            moment = self._now().astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
            tag = f"partial/{external_id}/{moment}"
            self._git_at(self.workspace, "tag", tag, branch)
        except DeliveryError, ValueError:
            return ""
        with suppress(DeliveryError):
            if self._git_at(self.workspace, "remote").strip():
                self._git_at(self.workspace, "push", "origin", f"refs/tags/{tag}")
        return f"committed work kept as tag {tag}."

    def _end_leftover_processes_in_folder(self, external_id: str) -> None:
        """End engine processes left running in the delivery's folder (t-GH-879).

        On 14 December an engine left its ``uv run dev-org check`` running in
        a delivery folder after the delivery's session ended; it then ran on
        its own for 25 minutes, halving both that run and the delivery's own
        check and writing the same result file. Before dev-org runs its own
        check here, it ends any engine-started process still in the delivery
        folder, so a leftover can no longer outlast its session or double up
        with the real check. Only a process that carries the engine's owner
        mark is ended: a process a person started by hand has no mark and is
        never dev-org's to stop. One trace event names each process ended, so
        the follow stream shows the clean-up as it happened; best-effort like
        every runner event.
        """
        leftovers = proc.leftovers(self._active_dir())
        if not leftovers:
            return
        for info in leftovers:
            proc.kill(info.pid)
        self._emit(
            {
                "event_type": "delivery.reaped_processes",
                "task_id": f"t-{external_id}",
                "external_id": external_id,
                "source": "dev-org",
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": {
                    "folder": str(self._active_dir()),
                    "processes": [{"pid": info.pid, "command": info.command} for info in leftovers],
                },
            }
        )

    def _changed_paths(self, branch: str) -> list[str]:
        """The files this delivery actually changed on its branch.

        The set of paths the branch adds over its merge-base with main, so
        the PR's details name the real files, not a guess. Falls back to
        empty when the range cannot be resolved (a local test worktree), so a
        delivery still opens rather than failing.
        """
        base = "origin/main" if self._git("remote").strip() else "main"
        try:
            out = self._git("diff", "--name-only", f"{base}...{branch}").strip()
            return [line.strip() for line in out.splitlines() if line.strip()]
        except DeliveryError:
            return []

    def _git(self, *args: str) -> str:
        """Run git in the active working tree; stdout, or an error on failure.

        In worktree mode the active tree is the delivery's own worktree
        (ADR-DEV-020); otherwise it is the shared ``workspace``. Git's common
        object store and refs are shared across worktrees, so every operation
        the delivery needs (fetch, rebase, push, rev-parse, log) works from
        the worktree exactly as it does from the shared workspace.
        """
        return self._git_at(self._active_dir(), *args)

    def _git_at(self, cwd: pathlib.Path, *args: str) -> str:
        """Run git in a working tree, never on a prompt, as the app on a remote call (issue #1359)."""
        git_bin, env = self._git_bin(), git_auth.git_env(args, self.gateway)
        done = subprocess.run(  # noqa: S603 - git with our own arguments
            [git_bin, *args], cwd=cwd, capture_output=True, text=True, timeout=60, check=False, env=env
        )
        if done.returncode != 0:
            raise git_auth.failure(args, fr.failure_detail(done.stderr))
        return done.stdout

    def _active_dir(self) -> pathlib.Path:
        """The working tree a delivery's git and engine operations run in.

        In worktree mode that is the delivery's own worktree (the one
        ``_ensure_clean_workspace`` created); in the legacy single-workspace
        mode it is the shared ``workspace`` itself.
        """
        return self._active_worktree or self.workspace

    @staticmethod
    def _git_bin() -> str:
        """The git executable's absolute path (S607: no partial path)."""
        found = shutil.which("git")
        if not found:
            message = "git is not installed"
            raise DeliveryError(message)
        return found

    @staticmethod
    def _branch_for(task: Task, issue: dict[str, object]) -> str:
        """One branch per delivery, fixed for every attempt of the issue.

        The branch is ``devorg/<issue>-<slug>``, built from the issue's own
        short-name line (GIT-R1), or its title when there is none, so the
        branch names the issue it carries and reads as the work, not a
        meaningless suffix. The name is deterministic: every attempt of the
        same issue builds the identical branch (GIT-R2), so one issue has one
        branch and one pull request.
        """
        return delivery_branch(task.external_id or task.id, slug=_branch_slug(issue))


def make_policy() -> PolicyEngine:
    """A policy that lets a worker push its branch and open a PR (the delivery's mandate)."""
    rules = [Rule(action, "allow", roles=frozenset({"worker"})) for action in (CREATE_PR, PUBLISH_BRANCH)]
    return PolicyEngine(version="1.0", rules=rules)


def _usage_part(usage: object, name: str) -> int | None:
    """One integer part of an engine's usage report, ``None`` when it did not report it.

    A usage report that is missing, or that names the part as something other
    than a whole number, contributes nothing to the record (unknown, never 0).
    """
    if usage is None:
        return None
    value = getattr(usage, name, None)
    if isinstance(value, bool):
        return None
    return value if isinstance(value, int) else None


def pr_merged_event(
    *,
    pr: str,
    merged_by: str,
    rule: str,
    approved_by: tuple[str, ...] = (),
    status_only: bool = False,
) -> dict[str, object]:
    """The one ``pr.merged`` event a merge leaves (GIT-R17/R23).

    Names who merged, the rule that let it merge, and who approved the change
    -- the approving reviewers' logins when there are any, or ``status_only``
    when the merge rested on the checks alone (no independent review was
    required). ``who_merged`` short-circuits to ``dev-org`` so the record can
    never be read as a person's merge.
    """
    normalized = merged_by or DELIVERY_AUTHOR_NAME
    number = str(pr).removeprefix("GH-").removeprefix("#")
    # A PR number is an integer for the record, but a test double or a
    # non-numeric id is kept as-is rather than guessed at a number.
    if number.isdigit():
        recorded: object = int(number)
    else:
        recorded = number
    return {
        "pr": recorded,
        "merged_by": normalized,
        "rule": str(rule),
        "approved_by": [str(name) for name in approved_by] or (["status_only"] if status_only else []),
        "status_only": bool(status_only),
        "who": normalized,
    }


def review_mandate_amendment(
    reviews: Sequence[dict[str, object]],
    *,
    operator_login: str | None = None,
) -> str:
    """The mandate text a changes-requested review adds to the next attempt.

    GIT-R28: a review by the operator's login that requests changes starts a
    new attempt on the same branch with the review's text and line comments.
    The newest such review's body, and each of its line comments as
    ``<path>:<line> <comment>``, are appended to the delivery mandate so the
    engine answers the review on the same branch. Anything else -- no review,
    a review by someone else, or one that did not request changes -- amends
    nothing.
    """
    requested: list[dict[str, object]] = []
    for review in reviews:
        if str(review.get("state") or "").upper() != "CHANGES_REQUESTED":
            continue
        author = review.get("user")
        if operator_login is not None and str(author or "") != str(operator_login):
            continue
        requested.append(review)
    if not requested:
        return ""
    newest = requested[-1]
    lines = [str(newest.get("body") or "").strip()]
    comments = newest.get("line_comments")
    if isinstance(comments, list):
        for comment in comments:
            if not isinstance(comment, Mapping):
                continue
            path = str(comment.get("path") or "")
            line = comment.get("line")
            text = str(comment.get("body") or "").strip()
            if text:
                location = f"{path}:{line}" if path and line is not None else path or ""
                lines.append(f"- {location} {text}" if location else f"- {text}")
    return "\n".join(line for line in lines if line)


#: The trace event types that open and close a delivery session, for the night
#: watch's stuck-kill decision (issue #529). A session is live between an
#: *opening* marker (the engine session actually started, or the loop picked
#: and is about to start it) and a *closing* marker (the turn ended, or the
#: deliver loop finished or gave the issue up for later). ``loop.failed`` is a
#: close: after an exception propagated out of the loop the treated issue is
#: no longer in flight, so the loop is between sessions.
_SESSION_OPEN_MARKERS = frozenset({"session.started", "loop.picked"})
_SESSION_CLOSE_MARKERS = frozenset({"session.ended", "loop.delivered", "loop.failed", "delivery.finished"})
_SESSION_MARKERS = _SESSION_OPEN_MARKERS | _SESSION_CLOSE_MARKERS


def _trace_tail_bytes(path: pathlib.Path) -> str:
    """The tail of a trace file, enough past sessions to decide liveness."""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - 64 * 1024))
            return handle.read()
    except OSError:
        return ""


def _occurred_epoch(value: object) -> int:
    """A trace timestamp as a Unix epoch, or 0 when it cannot be parsed."""
    if not isinstance(value, str) or not value:
        return 0
    try:
        return int(datetime.fromisoformat(value).timestamp())
    except ValueError:
        return 0


def live_engine_session_from_trace(trace: pathlib.Path | str) -> dict[str, object] | None:
    """The live engine session the trace records, or None when none is open.

    The night watch's stuck-kill decision (issue #529): a loop is *busy* when
    the trace's newest lifecycle marker opens a session (``session.started``,
    ``loop.picked``) that a later closing marker (``session.ended``,
    ``loop.delivered``, ``loop.failed``, ``delivery.finished``) has not put to
    rest. The engine can sit in one long model request without journaling
    progress for longer than the watch's stuck window, and it may run as a
    separate process the watch's process pattern misses; the trace — the
    engine's own recorded work — is therefore the authoritative signal. Only a
    loop the trace shows with *no* session at all is genuinely hung and safe to
    take down (issue #486).

    Returns None when no session is open (the loop is idle, or hung with
    nothing in flight) or the trace is unreadable/empty; the caller then falls
    back to its process guard. Otherwise returns the open session's task id,
    attempt id, start epoch, and opening marker, so the caller can log
    ``wait (live session N)`` and know *which* delivery is keeping the loop
    alive.
    """
    live = live_sessions.open_sessions(
        _trace_tail_bytes(pathlib.Path(trace)).splitlines(),
        open_markers=_SESSION_OPEN_MARKERS,
        close_markers=_SESSION_CLOSE_MARKERS,
        epoch_of=_occurred_epoch,
    )
    if not live:
        return None  # every task's newest marker closed its session, or there is none
    marker = live[0]  # the oldest open session, per task (issue #1016)
    return {
        "task_id": marker["task_id"],
        "attempt_id": marker["attempt_id"],
        "started_epoch": marker["occurred_epoch"],
        "marker": marker["event_type"],
    }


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
    "make_policy",
    "message_faults",
    "new_attempt_id",
    "pr_merged_event",
    "review_mandate_amendment",
]
