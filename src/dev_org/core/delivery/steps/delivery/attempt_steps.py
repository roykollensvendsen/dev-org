"""The steps one delivery attempt calls in order, in a file of their own (issue #2296).

``DeliveryRunner._run_attempt`` runs the engine, records the session's usage,
reads the engine's report, judges each acceptance criterion against the
checks, and marks a timed-out issue for splitting. :class:`AttemptStepsMixin` holds those
steps, unchanged, so ``DeliveryRunner`` inherits them the way it inherits
``GitStepsMixin`` and ``PrBodyMixin``; ``_run_attempt`` itself sits in
``attempt.py`` (issue #2326).
"""

from __future__ import annotations

import time
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

from dev_org.core.delivery.checks.refactor_evidence import only_moves
from dev_org.core.delivery.failures.engine_error import engine_error_record as error_record
from dev_org.core.delivery.steps.delivery import endings, fix_proof
from dev_org.core.delivery.steps.delivery import evidence as evidence_reading
from dev_org.core.delivery.steps.delivery.closing_report import against_closing, engine_closing
from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.core.delivery.steps.delivery.pricing import provider_of
from dev_org.core.delivery.steps.delivery.session_model import (
    claimed_money,
    claimed_part,
    read_session_usage,
    session_model,
)

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable
    from datetime import datetime

    from dev_org.core.delivery.steps.delivery.checks import CheckRunner
    from dev_org.core.delivery.steps.delivery.engine_report import EngineReport
    from dev_org.core.delivery.steps.delivery.ports import DeliveryGateway, EngineAdapter
    from dev_org.core.delivery.steps.delivery.pricing import ModelPrice
    from dev_org.foundation.state.models import Attempt, Task
    from dev_org.model.board.lifecycle import CriterionEvidence

__all__ = ["AttemptStepsMixin"]

_PRICE_FIELDS = ("price_per_million_in", "price_per_million_out", "price_source", "price_currency")


class AttemptStepsMixin:
    """The attempt's usage, report, criteria and split-marking steps (issue #2296)."""

    if TYPE_CHECKING:
        engine: EngineAdapter
        gateway: DeliveryGateway
        model: str
        phase: str
        price: ModelPrice | None
        _now: Callable[[], datetime]
        check_runner: CheckRunner
        scratch_root: pathlib.Path | None
        _ends_at: float | None

        def _emit(self, record: dict[str, object]) -> None: ...
        def _git(self, *args: str) -> str: ...
        def _active_dir(self) -> pathlib.Path: ...
        def _pr_title(self, branch: str, *, fallback: str) -> str: ...
        def _check_environment(self, attempt_id: str, tmpdir: pathlib.Path | None) -> dict[str, str]: ...

    def _emit_engine_error(self, error: Exception, *, task: Task, attempt: Attempt, external_id: str) -> None:
        """Journal one ``session.engine_error`` for a failed engine call (LOG-R25), best-effort."""
        run = {"task_id": task.id, "attempt_id": attempt.id, "external_id": external_id}
        run["occurred_at"] = self._now().isoformat()
        self._emit(error_record(error, model=self.model, provider=provider_of(self.model), envelope=run))

    def _record_session_usage(self, *, task: Task, attempt: Attempt, external_id: str) -> None:
        """Journal one ``session.usage`` record for the session that just ended.

        One record per engine session (LOG-R24): the tokens its adapter reported, its phase,
        and the price per million tokens in and out that held for its model, with the price's
        source (LOG-R34). What the engine did not report stays unknown, never 0. The record
        goes through the best-effort sink, so a logging failure never changes the delivery (A28).
        The record names its session; a session already recorded is never recorded twice.
        """
        session_id = self._usage_session_id(attempt)
        recorded: set[str] = vars(self).setdefault("_usage_sessions", set())
        if session_id in recorded:  # a second read of the same session (issue #6059)
            return
        recorded.add(session_id)
        usage = read_session_usage(self.engine)  # a usage read never fails the delivery
        self.model = session_model(usage, self.model)  # the model the session ran on (issue #1445)
        tokens_in = claimed_part(usage, "tokens_in")  # helper sessions counted in (issue #6500)
        tokens_out = claimed_part(usage, "tokens_out")
        latency_ms = _usage_part(usage, "latency_ms")
        request_id = found if isinstance(found := getattr(usage, "request_id", None), str) else None
        payload: dict[str, object] = {
            "model": self.model,
            "provider": provider_of(self.model),
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "tokens_per_s": _tokens_per_s(tokens_in, tokens_out, latency_ms),
            "latency_ms": latency_ms,
            "request_id": request_id,
            "retries": _usage_part(usage, "retries"),  # calls retried before they worked (t-GH-834)
            "phase": self.phase,
            "session_id": session_id,
            "money": claimed_money(usage),  # the engine's own word, never a settings price (DEL-R43)
            **_price_fields(self.price),
        }
        self._attempt_usage(attempt.id).append(payload)  # the pull request's details name it (DEL-R43)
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

    def _usage_session_id(self, attempt: Attempt) -> str:
        """The id of ``attempt``'s engine session: the engine's own, else the delivery's for this attempt.

        An engine that names no session of its own runs one session per attempt, so the
        delivery's session id joined to the attempt's id names it (issue #6059).
        """
        own = getattr(attempt, "engine_session_id", None)
        if isinstance(own, str) and own:
            return own
        return f"{getattr(self, 'session_id', 'ses-unknown')}/{attempt.id}"

    def _attempt_usage(self, attempt_id: str) -> list[dict[str, object]]:
        """The ``session.usage`` payloads this runner journaled for one attempt, oldest first."""
        kept: dict[str, list[dict[str, object]]] = vars(self).setdefault("_usage_by_attempt", {})
        return kept.setdefault(attempt_id, [])

    def _mark_waiting_for_split(self, *, external_id: str, task: Task, attempt: Attempt) -> None:
        """Mark a timed-out issue ``needs:split`` (:func:`endings.mark_waiting_for_split`)."""
        run = endings.Run(external_id, task.id, attempt.id, self._emit)
        endings.mark_waiting_for_split(run, self.gateway)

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
        """One evidence line per criterion of the issue (GIT-R14); see ``evidence_reading``.

        A criterion asking the PR body to state something is checked against
        the engine's last message instead of a test (issue #3760).
        """
        head = evidence_reading.BranchHead(
            git=self._git,
            name=branch,
            test_changed=lambda test: self._test_changed_on_branch(branch, test) or self._only_moves(branch),
            test_present=lambda test: evidence_reading.branch_holds_test(self._active_dir(), test),
        )
        junit = evidence_reading.read_junit_results(self._active_dir())
        lines = evidence_reading.criterion_evidence_lines(
            issue, report=report, verification=verification, junit=junit, head=head
        )
        return against_closing(lines, engine_closing(getattr(self, "engine", None)))

    def _prove_fix(self, *, branch: str, title: str, ids: tuple[str, str, str]) -> str:
        """The pull request's line on whether a fix's new tests fail without it (issue #4482).

        Empty when the pull request is no fix. The answer is journaled as
        ``delivery.fix_proof`` and stops nothing.
        """
        if not fix_proof.is_fix(self._pr_title(branch, fallback=title)):
            return ""
        task_id, attempt_id, external_id = ids
        started = time.monotonic()
        ground = fix_proof.Ground(
            git=self._git,
            runner=self.check_runner,
            env=lambda tmpdir: self._check_environment(attempt_id, tmpdir),
            workspace=self._active_dir(),
            scratch_root=self.scratch_root,
            ends_at=self._ends_at,
        )
        proof = fix_proof.prove(ground, branch)
        self._emit(
            {
                "event_type": fix_proof.FIX_PROOF_EVENT,
                "task_id": task_id,
                "attempt_id": attempt_id,
                "external_id": external_id,
                "source": "dev-org",
                "occurred_at": self._now().isoformat(),
                "payload": {
                    "answer": proof.answer,
                    "reason": proof.reason,
                    "tests": list(proof.tests),
                    "elapsed_s": round(time.monotonic() - started),
                },
            }
        )
        return proof.line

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


def _tokens_per_s(tokens_in: int | None, tokens_out: int | None, latency_ms: int | None) -> int | None:
    """Tokens in and out per second of latency, rounded half up; ``None`` when a part is unknown."""
    if latency_ms is None or latency_ms <= 0 or tokens_in is None or tokens_out is None:
        return None
    seconds = Decimal(latency_ms) / 1000
    return int((Decimal(tokens_in + tokens_out) / seconds).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _price_fields(price: ModelPrice | None) -> dict[str, object]:
    """The record's four price fields (LOG-R34); each stays ``None`` when it is not known."""
    if price is None:
        return dict.fromkeys(_PRICE_FIELDS)
    per_in, per_out = price.price_per_million_in, price.price_per_million_out
    return {
        "price_per_million_in": str(per_in) if per_in is not None else None,
        "price_per_million_out": str(per_out) if per_out is not None else None,
        "price_source": price.source,
        "price_currency": price.currency,
    }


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
