"""One small builder per followed event, looked up by the event's name (issue #2529).

The loop and the deliveries journal in the follow vocabulary; the log page
reads its own closed catalogue (LOG-R3). Each builder here translates one
followed event type into that catalogue's record, filling only what the event
carried and leaving what it did not learn as null, never guessed (LOG-R6). A
builder returns None when the event lacks what its catalogue line needs.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log import (
    DeliveryDiff,
    DeliveryWork,
    LogRecord,
    cleanup_lines,
    format_duration,
    logged_work_text,
    make_record,
    pause_words,
)

if TYPE_CHECKING:
    from collections.abc import Callable

#: The one project the log store records are written for. The log page shows
#: one project (OD-LOG-6); dev-org delivers on its own repository.
LOGGED_PROJECT = "roykollensvendsen/dev-org"

#: A finished reason the trace gives that is also a catalogue code; anything
#: else falls back, so a translated ``delivery.finished`` stays readable.
FINISHED_REASONS = {
    "no_change",
    "engine_died",
    "local_checks_failed",
    "pr_checks_failed",
    "conflict",
    "out_of_time",
}

_UNUSED = {"engine_s": None, "tokens": None, "money": None}


@dataclass(frozen=True)
class FollowedEvent:
    """What every builder reads from one followed trace record."""

    record: dict[str, object]
    payload: dict[str, object]
    issue: int | None
    at: datetime | None


def _picked(event: FollowedEvent) -> LogRecord:
    title = event.payload.get("title")
    if not isinstance(title, str):
        title = str(event.record.get("title") or "")
    priority = event.payload.get("priority")
    if not isinstance(priority, int):
        priority = 0
    return make_record(
        "delivery.picked",
        LOGGED_PROJECT,
        {"title": title, "priority": priority, "reason": "highest_priority"},
        issue=event.issue,
        occurred_at=event.at,
        text=title,
        details=(f"why: priority {priority}, ready, depends on nothing open",),
    )


def _finished_payload(outcome: str, reason: str) -> dict[str, object]:
    return {
        "outcome": outcome,
        "reason": reason,
        "duration_s": None,
        "used": dict(_UNUSED),
        "kept": None,
        "next": None,
    }


def _ended_details(payload: dict[str, object]) -> tuple[str, ...]:
    pr = payload.get("pr")
    step = payload.get("step")
    details: list[str] = []
    if isinstance(pr, int):
        details.append(f"pull request #{pr}")
    if isinstance(step, str) and step:
        details.append(f"stopped at {step}")
    details.extend(_checks_details(payload))
    return tuple(details)


def _checks_details(payload: dict[str, object]) -> list[str]:
    """Whether a draft's local checks passed, failed or never ran; nothing when not said (DEL-R12).

    A failure names the check and adds DEL-R63's line. A word other than
    ``passed`` or ``failed`` reads as not run, never as passed (BOX-R6).
    """
    checks = payload.get("checks")
    if checks is None:
        return []
    if checks == "passed":
        return ["checks passed"]
    if checks != "failed":
        return ["checks not run"]
    return _failed_checks_lines(payload)


def _failed_checks_lines(payload: dict[str, object]) -> list[str]:
    """``checks failed: <check>``, then the DEL-R63 line; a check that line names is not said twice."""
    check, said = str(payload.get("failed_check") or ""), str(payload.get("local_checks") or "")
    if not check or check in said:
        return ["checks failed", *([said] if said else [])]
    return [f"checks failed: {check}", *([said] if said else [])]


def _ended_outcome(payload: dict[str, object]) -> str:
    if payload.get("outcome") == "stopped":  # a provider refusal stops the attempt (DEL-R20)
        return "stopped"
    if payload.get("pr_opened") is True or payload.get("pr") is not None:
        return "done"
    return "failed"


def _ended(event: FollowedEvent) -> LogRecord:
    """The delivery's own one ``delivery.ended`` line (t-GH-851).

    Every way a delivery ended is journaled here in plain words, carrying the
    step, the reason, the attempt and the PR (or that none was opened); the
    log page draws it as one ``delivery.finished`` line.
    """
    reason = event.payload.get("reason")
    if not isinstance(reason, str) or not reason:
        reason = "delivery ended"
    attempt = event.payload.get("attempt")
    return make_record(
        "delivery.finished",
        LOGGED_PROJECT,
        _finished_payload(_ended_outcome(event.payload), reason),
        issue=event.issue,
        attempt=attempt if isinstance(attempt, int) else None,
        occurred_at=event.at,
        details=_ended_details(event.payload),
        claimed=("used",),
    )


def refusal_detail(why: str, next_step: str | None) -> dict[str, str]:
    """The ``detail`` of a ``refused`` line: its cause, and its fix only when there is one (LOG-R28).

    A refusal with no next step keeps no ``next``, so the log prints no empty
    ``next:`` line under it.
    """
    detail = {"why": why}
    if next_step and next_step.strip():
        detail["next"] = next_step
    return detail


def _refusal(event: FollowedEvent, why: object, next_step: object, text: str) -> LogRecord | None:
    """One ``refused`` line with its cause and its fix, or None when the cause is unknown (LOG-R28).

    Both stand in ``detail``, the object the catalogue already names for the
    values that explain a reason; a refusal with no next step keeps only its
    cause. A refusal that names no issue, such as a board nobody could read,
    refused no delivery and gets no line.
    """
    if event.issue is None or not isinstance(why, str):
        return None
    fix = next_step if isinstance(next_step, str) else None
    return make_record(
        "delivery.refused",
        LOGGED_PROJECT,
        {"reason": "not_set_up", "detail": refusal_detail(why, fix)},
        issue=event.issue,
        occurred_at=event.at,
        text=text,
    )


def _refused(event: FollowedEvent) -> LogRecord | None:
    """The hub check's own refusal, whose reason is the cause and whose detail is the fix (DEL-R33)."""
    return _refusal(
        event, event.payload.get("reason"), event.payload.get("detail"), "a check of dev-org doctor fails"
    )


def _failed(event: FollowedEvent) -> LogRecord | None:
    """A failed attempt's ``FAILED`` line, or ``refused`` when the delivery never started."""
    if "why" in event.payload:
        return _refusal(
            event, event.payload["why"], event.payload.get("next"), str(event.payload.get("error") or "")
        )
    reason = event.payload.get("reason")
    if not isinstance(reason, str) or reason not in FINISHED_REASONS:
        reason = "no_change"
    return make_record(
        "delivery.finished",
        LOGGED_PROJECT,
        _finished_payload("failed", reason),
        issue=event.issue,
        occurred_at=event.at,
        claimed=("used",),
    )


def _pr_opened(event: FollowedEvent) -> LogRecord | None:
    pr = event.payload.get("pr")
    if not isinstance(pr, int):
        return None
    return make_record(
        "pr.opened",
        LOGGED_PROJECT,
        {"pr": pr, "url": event.payload.get("url"), "draft": None, "labels": []},
        issue=event.issue,
        occurred_at=event.at,
    )


def _pr_checks(event: FollowedEvent) -> LogRecord | None:
    pr = event.payload.get("pr")
    outcome = event.payload.get("outcome")
    if not isinstance(pr, int) or not isinstance(outcome, str):
        return None
    return make_record(
        "pr.checks",
        LOGGED_PROJECT,
        {
            "pr": pr,
            "outcome": outcome,
            "passed": event.payload.get("passed"),
            "total": event.payload.get("total"),
            "duration_s": None,
            "failed": [],
            "commit": None,
        },
        issue=event.issue,
        occurred_at=event.at,
    )


def _pr_number(pr: object) -> object:
    """The loop's merge pass hands the number as text, the delivery as an integer.

    Both are kept as a number when numeric, never guessed.
    """
    if not isinstance(pr, str):
        return pr
    number = pr.removeprefix("GH-").removeprefix("#")
    return int(number) if number.isdigit() else pr


def _pr_merged(event: FollowedEvent) -> LogRecord | None:
    """The merge as the event names it: a hand merge says the operator (GIT-R23, issue #5740).

    An event that names no merger or rule is an older one dev-org armed. The
    approver the merge pass named is kept, and shown under the line; an older
    event that names none keeps it null (issue #5960).
    """
    pr = _pr_number(event.payload.get("pr"))
    commit = event.payload.get("merge_commit")
    if not isinstance(pr, int) or not isinstance(commit, str):
        return None
    by = str(event.payload.get("by") or "dev-org")
    rule = str(event.payload.get("rule") or "green_complete_unprotected")
    approved = event.payload.get("approved_by")
    approved_by = approved if isinstance(approved, str) and approved else None
    details = (f"approved by: {approved_by}",) if approved_by else ()
    return make_record(
        "pr.merged",
        LOGGED_PROJECT,
        {"pr": pr, "merge_commit": commit, "by": by, "rule": rule, "approved_by": approved_by},
        issue=_merged_issue(event),
        occurred_at=event.at,
        details=details,
    )


def _merged_issue(event: FollowedEvent) -> int | None:
    """The merge's issue: the task's, else the one the merge pass read from the pull request's body."""
    if event.issue is not None:
        return event.issue
    issue = _pr_number(event.payload.get("issue"))
    return issue if isinstance(issue, int) else None


def _work(event: FollowedEvent) -> LogRecord | None:
    """The ``work`` line of a delivery that opened a pull request (LOG-R27).

    The loop measures the pull request once, as the delivery returns, and
    ``loop.delivered`` carries the figures. A size nobody could read is null.
    """
    pr = _pr_number(event.payload.get("pr"))
    if not isinstance(pr, int) or event.payload.get("pr_opened") is not True:
        return None
    measured = event.payload.get("work")
    work = DeliveryWork.from_dict(measured if isinstance(measured, dict) else None)
    diff = work.diff or DeliveryDiff(files=None, additions=None, deletions=None)
    return make_record(
        "delivery.work",
        LOGGED_PROJECT,
        {
            "pr": pr,
            "commits": work.commits,
            "files_changed": diff.files,
            "lines_added": diff.additions,
            "lines_removed": diff.deletions,
        },
        issue=event.issue,
        occurred_at=event.at,
        text=logged_work_text(work, pr),
    )


def _branch_pushed(event: FollowedEvent) -> LogRecord | None:
    branch = event.payload.get("branch")
    if not isinstance(branch, str):
        return None
    return make_record(
        "branch.pushed",
        LOGGED_PROJECT,
        {"branch": branch, "commit": None, "rebased_at": None},
        issue=event.issue,
        occurred_at=event.at,
    )


def _named_things(entries: list[object]) -> list[dict[str, object]]:
    """The log's ``{kind, name}`` of each thing; the reason a thing was kept goes to the lines."""
    return [
        {"kind": entry.get("kind"), "name": entry.get("name")} for entry in entries if isinstance(entry, dict)
    ]


def _cleanup_done(event: FollowedEvent) -> LogRecord | None:
    removed, left_alone = event.payload.get("removed"), event.payload.get("left_alone")
    if not isinstance(removed, list) or not isinstance(left_alone, list):
        return None
    things = {"removed": _named_things(removed), "left_alone": _named_things(left_alone)}
    return make_record(
        "cleanup.done",
        LOGGED_PROJECT,
        {**things, "created_by": event.payload.get("created_by")},
        issue=event.issue,
        occurred_at=event.at,
        details=cleanup_lines(event.payload),
    )


_USAGE_FIELDS = ("model", "provider", "tokens_in", "tokens_out", "tokens_per_s", "latency_ms", "request_id")


def _session_usage(event: FollowedEvent) -> LogRecord:
    return make_record(
        "session.usage",
        LOGGED_PROJECT,
        {name: event.payload.get(name) for name in _USAGE_FIELDS},
        issue=event.issue,
        occurred_at=event.at,
    )


def _utc_text(value: object) -> str | None:
    """A time the trace wrote, in the log's UTC form, or None when it is not a time."""
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _quiet(event: FollowedEvent) -> LogRecord | None:
    """The loop's one ``delivery.quiet`` for a silence; the engine's state stays unknown (DEL-R18)."""
    silent_s = event.payload.get("silent_s")
    last_sign_at = _utc_text(event.payload.get("last_sign_at"))
    if not isinstance(silent_s, int) or last_sign_at is None:
        return None
    return make_record(
        "delivery.quiet",
        LOGGED_PROJECT,
        {"silent_s": silent_s, "last_sign_at": last_sign_at, "engine_alive": None, "ends_by": None},
        issue=event.issue,
        occurred_at=event.at,
        text=f"no sign of life for {silent_s // 60} min",
    )


#: The words for who asked the loop to stop, by the request's ``asker`` (LOG-R26).
_ASKER_WORDS = {"operator": "the operator", "test": "a test", "unknown": "someone unknown"}


def asked_by_words(requested_by: dict[str, object]) -> str:
    """``asked by`` and who asked, with the command the operator or a test ran (LOG-R26)."""
    asker = str(requested_by.get("asker") or "unknown")
    words = f"asked by {_ASKER_WORDS.get(asker, asker)}"
    program = requested_by.get("by")
    if asker in {"operator", "test"} and isinstance(program, str) and program:
        words += f" with {program}"
    return words


def _stopped(event: FollowedEvent) -> LogRecord | None:
    """The loop's ``loop stopped``: its reason, and who asked when someone did (LOG-R26).

    The catalogue does not name ``requested_by`` yet (the log page lists it as
    not built), so the store's record says who asked in its text alone, while
    the trace record keeps the whole request.
    """
    reason = event.payload.get("reason")
    if not isinstance(reason, str):
        return None
    ran_s = event.payload.get("ran_s")
    runs_on = event.payload.get("runs_on")
    payload: dict[str, object] = {
        "reason": reason,
        "ran_s": ran_s if isinstance(ran_s, int) else None,
        "last_event_at": _utc_text(event.payload.get("last_event_at")),
        "runs_on": runs_on if isinstance(runs_on, list) else [],
    }
    text = reason
    requested_by = event.payload.get("requested_by")
    if isinstance(requested_by, dict):
        text = f"{reason}, {asked_by_words(requested_by)}"
    return make_record("loop.stopped", LOGGED_PROJECT, payload, occurred_at=event.at, text=text)


def _pause_text(reason: str, error: object) -> str:
    """The reason's words, and the fault's first line after them when a look failed (DEL-R47)."""
    fault = str(error or "").strip()
    if reason != "look_failed" or not fault:
        return pause_words(reason)
    return f"{pause_words(reason)}: {fault.splitlines()[0]}"


def _paused(event: FollowedEvent) -> LogRecord | None:
    """The loop's ``LOOP PAUSED``, with the catalogue's fields only (issue #5569)."""
    reason = event.payload.get("reason")
    if not isinstance(reason, str) or not reason:
        return None
    resumes = event.payload.get("resumes")
    return make_record(
        "loop.paused",
        LOGGED_PROJECT,
        {"reason": reason, "resumes": resumes if isinstance(resumes, str) else None},
        occurred_at=event.at,
        text=_pause_text(reason, event.payload.get("error")),
    )


def _resumed(event: FollowedEvent) -> LogRecord | None:
    """The loop's one ``loop resumed`` line, saying how long it was paused and what ended it (issue #5569)."""
    paused_s, by = event.payload.get("paused_s"), event.payload.get("by")
    if not isinstance(paused_s, int) or not isinstance(by, str):
        return None
    return make_record(
        "loop.resumed",
        LOGGED_PROJECT,
        {"paused_s": paused_s, "by": by},
        occurred_at=event.at,
        text=f"after {format_duration(paused_s)}",
    )


#: How a followed event becomes a log event: one builder per followed event
#: name. Progress rows (``task.progress``) have no log line (LOG-R16), and an
#: event with no entry here is left to the trace and the durable store, not the
#: log page. The per-look ``loop.skipped`` bookkeeping of every waiting issue is
#: left out too: the log page names silence in one ``idle`` line (LOG-R7).
RECORD_BUILDERS: dict[str, Callable[[FollowedEvent], LogRecord | None]] = {
    "loop.picked": _picked,
    "loop.failed": _failed,
    "loop.delivered": _work,
    "delivery.ended": _ended,
    "delivery.refused": _refused,
    "pr.opened": _pr_opened,
    "pr.checks": _pr_checks,
    "pr.merged": _pr_merged,
    "branch.pushed": _branch_pushed,
    "cleanup.done": _cleanup_done,
    "session.usage": _session_usage,
    "delivery.quiet": _quiet,
    "loop.stopped": _stopped,
    "loop.paused": _paused,
    "loop.resumed": _resumed,
}
