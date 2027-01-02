"""How a delivery attempt ends: its one ending event, a draft's release, and a merge's close-out.

Every way an attempt stops reaches :func:`emit_delivery_ended` once
(t-GH-851). A draft that ran out of time is released with its work kept
under a tag (:func:`release_partial`) and its issue marked to wait for a
split (:func:`mark_waiting_for_split`). A pull request that merged is
closed out on the board (:func:`finish_merged`, :func:`finalize_merged`).
The runner keeps a thin method for each, so its callers stay unchanged;
these functions take the runner's state as small objects instead of the
runner itself (slice D5 of docs/design/module-map.md, issue #1812).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast

from dev_org.core.delivery.steps.delivery import evidence as evidence_reading
from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.core.delivery.steps.delivery.late_checks import is_skipped
from dev_org.core.delivery.steps.delivery.ports import (
    DeliveryGateway,
    IssueLabelGateway,
    MergedGateway,
    PartialReleaseGateway,
    PrFinalizeGateway,
    SplitNoteGateway,
)
from dev_org.core.delivery.workspace.workspace import housekeeping
from dev_org.core.merge.ci import ci_budget
from dev_org.core.merge.gate.comments import render_done_comment
from dev_org.core.plan.slices.split import TimeoutNoteFields, write_timeout_note
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL as LABEL_NEEDS_SPLIT
from dev_org.model.names.labels import READY_LABEL as LABEL_READY
from dev_org.model.results import attempt_count
from dev_org.model.results.junit_results import HEAD_NOT_CHECKED
from dev_org.model.results.verdicts import tick_criteria_in_body

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Mapping

    from dev_org.core.merge.gate.comments import CommentBoard
    from dev_org.model.board.lifecycle import AttemptOutcome

#: The state field value that closes an issue on the board (GIT-R24 step 1).
#: Provider-neutral: the adapter maps it to the board's own "closed" word.
ISSUE_CLOSED_STATE = "closed"

#: How many attempts the partial release makes against the gateway before it
#: reports ``delivery.partial_release_failed`` (t-GH-606). A draft PR makes the
#: issue unpickable until it is released, so a single transient gateway/network
#: slip must not strand it (the 2026-12-10 incident: a flaky ``gh`` JSON answer
#: logged a failed release and no partial tag, though the work was preserved on
#: the branch). The gateway adapter may itself retry a transient answer, so
#: these attempts are the core's own last line before it reports: each one calls
#: the ``release_partial_pr`` contract, and the adapter only closes the draft
#: after the work is preserved, so an exhausted retry leaves the draft open and
#: the head on its branch.
PARTIAL_RELEASE_ATTEMPTS = 3

#: How long the core sleeps between partial-release attempts (t-GH-606). A short
#: bounded pause lets a flaky network or API answer clear before the next try,
#: while the small bound keeps a persistent outage from holding the delivery
#: open for long: three attempts at one second each.
PARTIAL_RELEASE_BACKOFF_S = 1

#: Every way the runner's ``deliver`` ends (RUN-R2, issue #6867). No path may
#: lose the engine's work or keep the issue's claim, so each name has a row in
#: the table of kill tests (``tests/test_every_end_keeps_work.py``), and a new
#: path is added here together with its row.
EXIT_PATHS: tuple[str, ...] = (
    "opened",  # a ready pull request opened
    "opened_draft",  # out of time: a draft pull request opened
    "already_on_main",  # the branch adds nothing to main, which holds the work
    "stopped_at_prepare",  # refused before the engine ran
    "engine_failed",  # the engine's own error
    "provider_refused",  # the provider refused to serve: stopped, never failed (DEL-R20)
    "crashed",  # any other exception out of the attempt
)

#: The words the ``checks`` field of a draft's ``delivery.ended`` takes (DEL-R12).
CHECKS_PASSED, CHECKS_FAILED, CHECKS_NOT_RUN = "passed", "failed", "not run"


def checks_verdict(verification: Mapping[str, object]) -> str:
    """Whether the local checks on the pushed head passed, failed or never ran (DEL-R12).

    ``passed`` needs every check run and passed; a check that ran and failed
    is ``failed``; anything else, such as a late delivery's skipped checks or
    a head no check ran on, is ``not run`` and never reads as passed (BOX-R6).
    """
    results = verification.get("results")
    if verification.get(HEAD_NOT_CHECKED) or not isinstance(results, list) or not results:
        return CHECKS_NOT_RUN
    ran = [item for item in results if isinstance(item, dict) and not is_skipped(item)]
    if any(not item.get("passed") for item in ran):
        return CHECKS_FAILED
    return CHECKS_PASSED if len(ran) == len(results) else CHECKS_NOT_RUN


@dataclass(frozen=True)
class Run:
    """The identity every ending event names, and where the events are written."""

    external_id: str
    task_id: str
    attempt_id: str
    emit: Callable[[dict[str, object]], None]

    def event(self, event_type: str, payload: dict[str, object]) -> None:
        """Journal one delivery event for this run, best-effort through ``emit``."""
        self.emit(
            {
                "event_type": event_type,
                "task_id": self.task_id,
                "attempt_id": self.attempt_id,
                "external_id": self.external_id,
                "source": "dev-org",
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": payload,
            }
        )


@dataclass(frozen=True)
class Ending:
    """What the one ``delivery.ended`` event says about how the attempt stopped."""

    reason: str
    step: str
    pr: object | None
    draft: bool = False
    partial: bool = False


@dataclass(frozen=True)
class AttemptState:
    """The runner's facts about the attempt that the ending event reports."""

    number: int
    draft_released: bool
    draft_kept: bool
    facts: Mapping[str, object]
    ledger: pathlib.Path | None


@dataclass(frozen=True)
class Draft:
    """The draft pull request a partial delivery left, and the head it pushed."""

    pr: str
    branch: str
    head_sha: str


@dataclass(frozen=True)
class Merge:
    """The facts of one merged pull request that GIT-R17's record and comment name."""

    external_id: str
    pr: str
    branch: str
    outcome: AttemptOutcome
    merged_by: str
    rule: str = ""
    approved_by: tuple[str, ...] = ()
    status_only: bool = False
    merged_at: datetime | None = None
    event: dict[str, object] = field(default_factory=dict)


def emit_delivery_ended(run: Run, ending: Ending, state: AttemptState) -> int:
    """Write the one ``delivery.ended`` event of an attempt, best-effort.

    Every way a delivery can end -- a PR opened, a draft released or kept,
    a failure before any PR, a crash -- reaches this once (t-GH-851). The
    event names the step it stopped at, the reason in plain words, the
    attempt's number and identity, the issue, and the pull request number
    or ``None`` when none was opened. A draft that this attempt closed
    (released, its work tagged) or kept open says so in the same event.
    Like every delivery event the write is best-effort: it never changes
    the delivery. Returns the issue's failed attempts since its last success,
    this one included; 0 when it was no failure or nothing keeps the count.
    """
    payload: dict[str, object] = {
        "issue": run.external_id,
        "attempt": state.number,
        "attempt_id": run.attempt_id,
        "step": ending.step,
        "reason": ending.reason,
        "pr": ending.pr,
        "pr_opened": ending.pr is not None,
        "draft": ending.draft,
        "partial": ending.partial,
    }
    if ending.reason.startswith(attempt_count.STOPPED_PREFIX):  # a provider refusal is stopped (DEL-R20)
        payload["outcome"] = "stopped"
    if ending.draft:  # a draft also names its failing tests and unchecked criteria (issue #1117)
        payload["draft_released"] = bool(state.draft_released)
        payload["draft_kept"] = bool(state.draft_kept)
        payload |= state.facts
    failures = 0
    # A ready PR resets the attempt ledger (#1139); a stopped or partial attempt leaves it as it was:
    # only an attempt that ends FAILED counts towards giving up (DEL-R14, issue #6057).
    if state.ledger is not None and not ending.partial and attempt_count.counts_as_failure(ending.reason):
        facts = dict(state.facts)
        failed = ci_budget.failed(ending.reason, pr=ending.pr, draft=ending.draft, facts=facts)  # issue #1308
        failures = attempt_count.record_end(state.ledger, run.external_id, failed=failed)
    run.event("delivery.ended", payload)
    return failures


def release_partial(run: Run, gateway: DeliveryGateway, draft: Draft) -> str:
    """Preserve a partial delivery and close its draft when the gateway can.

    A draft PR makes ``has_open_pr`` true, so the issue is never re-picked
    until the draft is released (t-GH-488, BH3). When the gateway supports
    it, this tags the pushed head on origin, closes the draft, and removes
    the branch claim, then journals a ``delivery.partial_released`` event
    carrying the tag and the closure so the report can name them (BL5).
    Without the operation the partial is left for the merge gate, which is
    the release backstop; a failed release is reported, never silent.
    Returns the tag name, or "" when nothing was released (the draft is kept).

    The release is retried a bounded number of times with a short backoff
    (t-GH-606): a single transient gateway or network slip must not strand
    the issue, so ``delivery.partial_release_failed`` is only reported once
    ``PARTIAL_RELEASE_ATTEMPTS`` attempts have all failed. The event then
    names the branch as the fallback retrieval point, because the
    ``release_partial_pr`` contract closes the draft only after the work is
    preserved -- by the tag, or by the branch that still holds the head -- so
    an exhausted retry leaves the draft open and the head reachable on its
    branch, the durable fallback the morning report can point at.
    """
    if not isinstance(gateway, PartialReleaseGateway):
        run.event(
            "delivery.partial_not_released",
            {"branch": draft.branch, "pr": draft.pr, "reason": "gateway cannot release"},
        )
        return ""
    tag, error_message, attempts = _try_release(gateway, run.external_id, draft)
    if tag:
        payload: dict[str, object] = {"branch": draft.branch, "pr": draft.pr, "issue": run.external_id}
        run.event("delivery.partial_released", payload | {"tag": tag, "closure": "closed"})
        return tag
    # The release never produced a tag, so the work is preserved only by the
    # branch: ``release_partial_pr`` closes the draft only after the work is
    # preserved, so an exhausted retry leaves the draft open and the head
    # commit reachable on origin under ``branch``. Name that branch as the
    # fallback retrieval point (t-GH-606): it is where a person -- or the
    # morning report -- finds the work without the tag.
    run.event(
        "delivery.partial_release_failed",
        {
            "branch": draft.branch,
            "pr": draft.pr,
            "error": error_message,
            "attempts": attempts,
            "head_sha": draft.head_sha,
            "fallback": {"kind": "branch", "ref": draft.branch, "commit": draft.head_sha},
            "draft_closed": False,
        },
    )
    return ""


def _try_release(gateway: PartialReleaseGateway, issue: str, draft: Draft) -> tuple[str, str, int]:
    """Call the release up to ``PARTIAL_RELEASE_ATTEMPTS`` times: (tag, last error, attempts)."""
    tag = ""
    error_message = ""
    attempts = 0
    for _ in range(PARTIAL_RELEASE_ATTEMPTS):
        attempts += 1
        try:
            done = gateway.release_partial_pr(
                pr=draft.pr, branch=draft.branch, head_sha=draft.head_sha, issue=issue
            )
            tag = str(done or "")
        except Exception as error:  # noqa: BLE001 - a failed release is recorded, the delivery still returned
            error_message = str(error)
            if attempts < PARTIAL_RELEASE_ATTEMPTS:
                time.sleep(PARTIAL_RELEASE_BACKOFF_S)
            continue
        break
    return tag, error_message, attempts


def mark_waiting_for_split(run: Run, gateway: DeliveryGateway) -> None:
    """Mark a timed-out issue ``needs:split`` so the loop never re-picks it.

    A partial (timeout) delivery keeps ``ready`` on the issue and only the
    closed draft PR carries ``needs:split``, so without this the next fetch
    re-picks the issue and the half-done work runs out of time again
    (13 December: issue #754 was re-picked within thirteen minutes). Tagging the issue itself hands the
    selector its existing BOARD-R9 gate: an issue marked ``needs:split`` is
    never picked until ``dev-org approve`` carries the split out. Best-effort
    and anonymous, like ``released_split.mark`` (issue #1274).
    """
    if not isinstance(gateway, IssueLabelGateway):
        return
    try:
        gateway.add_issue_label(run.external_id, LABEL_NEEDS_SPLIT)
    except Exception as error:  # noqa: BLE001 - a failed issue label must not fail the delivery
        run.event("delivery.split_wait_mark_failed", {"error": str(error)})
        return
    run.event("delivery.split_wait_marked", {"label": LABEL_NEEDS_SPLIT})


@dataclass(frozen=True)
class SplitNote:
    """What the ``split`` note of an attempt out of time is written from (BOARD-R28 step 4)."""

    outcome: AttemptOutcome
    answer: Mapping[str, object] | None
    pr: str
    attempt: int


def write_split_note(run: Run, gateway: DeliveryGateway, note: SplitNote) -> None:
    """Write the time-out's ``split`` note on the issue once, best-effort (issue #6521).

    The note holds the engine's proposal when it meets BOARD-R29, and says
    ``No split is proposed.`` otherwise; the split module decides which and
    words it. The note names the attempt in a hidden line, so a second look
    at the same ending writes no second note. A gateway without comments,
    or a failed write, leaves the delivery as it was and is journaled.
    """
    number = run.external_id.removeprefix("GH-")
    if not isinstance(gateway, SplitNoteGateway) or not number.isdigit():
        return
    fields = TimeoutNoteFields(
        issue=int(number),
        verdicts=evidence_reading.verdicts_from_outcome(note.outcome),
        pr=_number_or_none(note.pr),
        attempt=note.attempt,
        when=datetime.now(UTC),
        ending=run.attempt_id,
    )
    try:
        posted = write_timeout_note(cast("CommentBoard", gateway), fields, note.answer)
    except (RuntimeError, OSError, ValueError) as error:  # a failed note must not fail the delivery
        run.event("delivery.split_note_failed", {"error": str(error)})
        return
    run.event("delivery.split_note_written" if posted.posted else "delivery.split_note_kept", {"pr": note.pr})


def _number_or_none(pr: str) -> int | None:
    """A pull request's number from its name (``PR-12``, ``#12`` or ``12``), or None."""
    digits = pr.rsplit("-", 1)[-1].lstrip("#")
    return int(digits) if digits.isdigit() else None


def _clean_branch_up(gateway: MergedGateway, branch: str, remove_worktree: Callable[[str], object]) -> None:
    """Take a merged branch's worktree down, and its remote branch only when dev-org pushed it.

    A same-named branch a person's session pushed first has no line in
    dev-org's record, so it stays on the remote (GIT-R2, DEL-R10).
    """
    remove_worktree(branch)  # worktree gone (or already gone) after the merge
    if housekeeping.owns_remote_branch(branch):
        gateway.delete_remote_branch(branch)


def finish_merged(
    gateway: DeliveryGateway,
    merge: Merge,
    *,
    remove_worktree: Callable[[str], object],
    emit: Callable[..., None] | None = None,
) -> dict[str, object]:
    """Close out a PR that has merged, in GIT-R23 to R25's order.

    Called once dev-org's own record opened (GIT-R22) and the merge has
    happened. It writes the one ``pr.merged`` event (``merge.event``) and the
    one done-kind merged comment, each naming who merged, the rule and who
    approved (including ``status_only``), then closes the issue, ticks each
    checked criterion, moves the board and cleans the branch up. Only a
    record that calls the delivery complete may be finished; a record
    that is not complete -- or a branch a person opened -- changes
    nothing and raises.
    """
    if not merge.outcome.complete:
        message = "a pull request is only finished when its record is complete"
        raise DeliveryError(message)
    if not str(merge.branch).startswith("devorg"):
        message = "never finish a pull request dev-org's own record did not open"
        raise DeliveryError(message)
    if not isinstance(gateway, MergedGateway):
        message = "the gateway cannot finish a merged pull request"
        raise DeliveryError(message)
    when = merge.merged_at or datetime.now(UTC)
    approved = _approval_names(merge.approved_by, status_only=merge.status_only)
    if emit is not None:
        emit("pr.merged", merge.event)
    verdicts = evidence_reading.verdicts_from_outcome(merge.outcome)
    # Close the issue, tick the checked criteria, move the board, write
    # the one done-kind merged comment, then clean the branch up.
    external_id = merge.external_id
    gateway.update_issue(external_id, {"state": "closed"})
    body = str(gateway.read_issue(external_id).get("body") or "")
    ticked = tick_criteria_in_body(body, verdicts)
    if ticked != body:
        gateway.update_issue(external_id, {"body": ticked})
    gateway.move_card(external_id, "Done")
    summary = []
    if merge.rule:
        summary.append(f"Merged by {merge.merged_by} under the rule: {merge.rule}.")
    summary.append(f"Approvals: {approved}." if approved else "Approvals: none.")
    comment = render_done_comment(pr=merge.pr, merged_at=when, verdicts=verdicts, summary_lines=summary)
    gateway.add_issue_comment(external_id, comment)
    _clean_branch_up(gateway, merge.branch, remove_worktree)
    return {
        "pr": merge.pr,
        "external_id": external_id,
        "branch": merge.branch,
        "outcome": merge.outcome.kind,
        "merged_by": merge.merged_by,
        "rule": merge.rule,
        "approved_by": approved,
        "event": "pr.merged",
        "comment": "done",
        "cleaned_up": True,
    }


def finalize_merged(
    gateway: DeliveryGateway, *, external_id: str, pr: str, outcome: AttemptOutcome
) -> dict[str, object]:
    """Finalize a delivery whose PR has merged (GIT-R24, GIT-R23, BOARD-R25).

    After the merge dev-org must not leave the issue standing ``ready``
    with its criteria unticked, or the loop delivers it again (the 5.12
    run: #434 stayed ready after its merge and would have been re-picked).
    This closes the issue when it is still open, drops the ``ready``
    label so it is never re-picked even while it lingers on the open
    board, and ticks each acceptance-criterion box the merged PR showed
    as checked, matched by its number. When the issue's criteria changed
    after dev-org wrote the body, nothing is ticked (GIT-R24 step 2); the
    issue is still closed. Returns what this step changed.
    """
    if not isinstance(gateway, PrFinalizeGateway):
        message = "the gateway cannot finalize a merged delivery"
        raise DeliveryError(message)
    issue = gateway.read_issue(external_id)
    changed: dict[str, object] = {"pr": pr, "closed": False, "dropped_ready": False, "ticked": 0}
    fields: dict[str, object] = {}
    changed["closed"] = _close_if_open(issue, fields)
    changed["dropped_ready"] = _drop_ready(issue, fields)
    changed["ticked"] = _tick_checked_criteria(issue, outcome, fields)
    if fields:
        gateway.update_issue(external_id, fields)
    return changed


def _close_if_open(issue: Mapping[str, object], fields: dict[str, object]) -> bool:
    """Ask to close the issue unless it is closed already; say whether it asked.

    An issue with no state counts as open.
    """
    if str(issue.get("state") or "OPEN").upper() == "CLOSED":
        return False
    fields["state"] = ISSUE_CLOSED_STATE
    return True


def _drop_ready(issue: Mapping[str, object], fields: dict[str, object]) -> bool:
    """Ask to remove the ``ready`` label when the issue has it; say whether it asked."""
    labels = _issue_labels(issue)
    if LABEL_READY not in labels:
        return False
    fields["labels"] = tuple(label for label in labels if label != LABEL_READY)
    return True


def _tick_checked_criteria(
    issue: Mapping[str, object], outcome: AttemptOutcome, fields: dict[str, object]
) -> int:
    """Ask to tick the criteria the merged PR showed checked; return how many.

    Nothing is ticked when the record has no evidence, when the issue's
    criteria changed after dev-org wrote the body (GIT-R24 step 2), or when
    ticking leaves the body as it was.
    """
    body = str(issue.get("body") or "")
    if not outcome.evidence:
        return 0
    if not evidence_reading.criteria_unchanged(body, outcome):
        return 0
    ticked = tick_criteria_in_body(body, evidence_reading.ticked_verdicts(outcome))
    if ticked == body:
        return 0
    fields["body"] = ticked
    return sum(1 for item in outcome.evidence if item.ticked)


def _approval_names(approved_by: tuple[str, ...], *, status_only: bool) -> str:
    """Whose approval the merged comment names, in one quotable phrase.

    Approving logins are named as a comma-joined list; when the merge rested
    on the checks alone (no required review) the approval was ``status_only``;
    otherwise the change merged on a record with no approval to name.
    """
    if approved_by:
        return ", ".join(str(name) for name in approved_by)
    return "status_only" if status_only else "none"


def _issue_labels(issue: Mapping[str, object]) -> list[str]:
    """The issue's labels, whatever shape the board stores them in.

    A board that stores no labels, or stores them as a set rather than a
    list, still yields a plain list of names (empty when there are none).
    """
    labels = issue.get("labels")
    if isinstance(labels, (list, tuple, set, frozenset)):
        return [str(label) for label in labels]
    return []
