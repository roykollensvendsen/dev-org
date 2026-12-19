"""Followed events as journal records, and the writers that store them.

The loop and the deliveries journal in the follow vocabulary; the log page
reads its own closed catalogue (LOG-R3). This module translates one followed
event into that catalogue's shape and offers the best-effort sinks that append
each event to the log store, the ``follow.jsonl`` trace and the durable store.
Every sink is best-effort: a failed write never fails the loop or the delivery
(A28).
"""

from __future__ import annotations

import contextlib
import json
import re
from datetime import datetime
from typing import TYPE_CHECKING

import psycopg

from dev_org import hub_log
from dev_org.core.log import FileLogStore, LogError, LogRecord, make_record
from dev_org.follow.trace import _event_from_trace
from dev_org.profile import hub_credentialed, require_hub_dsn
from dev_org.state.models import Attempt, Task
from dev_org.state.pg_store import PostgresStore

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

#: One followed event as it is journaled: a plain mapping.
Record = dict[str, object]

#: The one project the log store records are written for. The log page shows
#: one project (OD-LOG-6); dev-org delivers on its own repository.
_LOGGED_PROJECT = "roykollensvendsen/dev-org"

#: A finished reason the trace gives that is also a catalogue code; anything
#: else falls back, so a translated ``delivery.finished`` stays readable.
_FINISHED_REASONS = {
    "no_change",
    "engine_died",
    "local_checks_failed",
    "pr_checks_failed",
    "conflict",
    "out_of_time",
}

#: Nothing learned about what a finished delivery used (LOG-R6).
_UNKNOWN_USE = {"engine_s": None, "tokens": None, "money": None}


def log_store(place: str | pathlib.Path | None = None) -> FileLogStore:
    """The one log store, from the one log setting (LOG-R2, LOG-R9).

    The composition root (ADR-DEV-013) chooses the concrete store: the
    core contract in :mod:`dev_org.core.log` knows the record shape, the
    closed catalogue and the order, never where the store lives. The
    place comes from ``place``, else the ``DEVORG_LOG_DIR`` setting,
    else the operator default; a ``[log] copy`` setting copies it (t-GH-913).
    A test writer is refused at the operator's place by the store itself.
    """
    return hub_log.log_store(place)


def _issue_from_task(task_id: str) -> int | None:
    """The issue number a ``t-GH-<n>`` task id names, or None."""
    match = re.match(r"^t-GH-(\d+)$", task_id.strip())
    return int(match[1]) if match else None


def record_moment(value: object) -> datetime | None:
    """One trace record's ``occurred_at`` as a datetime, or None."""
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except TypeError, ValueError:
        return None


class _Event:
    """The parts of one followed event every translation reads."""

    def __init__(self, record: Record) -> None:
        raw_payload = record.get("payload")
        self.record = record
        self.payload: Record = raw_payload if isinstance(raw_payload, dict) else {}
        self.issue = _issue_from_task(str(record.get("task_id") or ""))
        self.at = record_moment(record.get("occurred_at"))

    def make(self, event: str, fields: Record, *, claimed: tuple[str, ...] = ()) -> LogRecord:
        """The catalogue record ``event`` with ``fields``, for this event's issue and moment."""
        at = self.at
        return make_record(event, _LOGGED_PROJECT, fields, issue=self.issue, occurred_at=at, claimed=claimed)


def _picked(event: _Event) -> LogRecord | None:
    title = event.payload.get("title")
    if not isinstance(title, str):
        title = str(event.record.get("title") or "")
    priority = event.payload.get("priority")
    if not isinstance(priority, int):
        priority = 0
    return make_record(
        "delivery.picked",
        _LOGGED_PROJECT,
        {"title": title, "priority": priority, "reason": "highest_priority"},
        issue=event.issue,
        occurred_at=event.at,
        text=title,
        details=(f"why: priority {priority}, ready, depends on nothing open",),
    )


def _finished_fields(outcome: str, reason: str) -> Record:
    return {
        "outcome": outcome,
        "reason": reason,
        "duration_s": None,
        "used": dict(_UNKNOWN_USE),
        "kept": None,
        "next": None,
    }


def _ended(event: _Event) -> LogRecord | None:
    """The delivery's own one ``delivery.ended`` line (t-GH-851).

    Every way a delivery ended is journaled here in plain words, carrying the
    step, the reason, the attempt and the PR (or that none was opened). The log
    page draws it as one ``delivery.finished`` line naming the reason and, when
    there is a pull request, that PR.
    """
    payload = event.payload
    reason = payload.get("reason")
    if not isinstance(reason, str) or not reason:
        reason = "delivery ended"
    pr = payload.get("pr")
    step = payload.get("step")
    attempt = payload.get("attempt")
    details: list[str] = []
    if isinstance(pr, int):
        details.append(f"pull request #{pr}")
    if isinstance(step, str) and step:
        details.append(f"stopped at {step}")
    outcome = "done" if payload.get("pr_opened") is True or pr is not None else "failed"
    return make_record(
        "delivery.finished",
        _LOGGED_PROJECT,
        _finished_fields(outcome, reason),
        issue=event.issue,
        attempt=int(attempt) if isinstance(attempt, int) else None,
        occurred_at=event.at,
        details=tuple(details),
        claimed=("used",),
    )


def _failed(event: _Event) -> LogRecord | None:
    reason = event.payload.get("reason")
    if not isinstance(reason, str) or reason not in _FINISHED_REASONS:
        reason = "no_change"
    return event.make("delivery.finished", _finished_fields("failed", reason), claimed=("used",))


def _pr_opened(event: _Event) -> LogRecord | None:
    pr = event.payload.get("pr")
    if not isinstance(pr, int):
        return None
    return event.make("pr.opened", {"pr": pr, "url": event.payload.get("url"), "draft": None, "labels": []})


def _pr_checks(event: _Event) -> LogRecord | None:
    payload = event.payload
    pr = payload.get("pr")
    outcome = payload.get("outcome")
    if not isinstance(pr, int) or not isinstance(outcome, str):
        return None
    fields: Record = {
        "pr": pr,
        "outcome": outcome,
        "passed": payload.get("passed"),
        "total": payload.get("total"),
        "duration_s": None,
        "failed": [],
        "commit": None,
    }
    return event.make("pr.checks", fields)


def _pr_merged(event: _Event) -> LogRecord | None:
    pr = event.payload.get("pr")
    # The loop's own merge pass hands the number as text, the delivery as
    # an integer; both are kept as a number when numeric, never guessed.
    if isinstance(pr, str):
        number = pr.removeprefix("GH-").removeprefix("#")
        pr = int(number) if number.isdigit() else pr
    commit = event.payload.get("merge_commit")
    if not isinstance(pr, int) or not isinstance(commit, str):
        return None
    fields: Record = {"pr": pr, "merge_commit": commit, "by": "dev-org", "rule": "green_complete_unprotected"}
    return event.make("pr.merged", fields)


def _branch_pushed(event: _Event) -> LogRecord | None:
    branch = event.payload.get("branch")
    if not isinstance(branch, str):
        return None
    return event.make("branch.pushed", {"branch": branch, "commit": None, "rebased_at": None})


_USAGE_FIELDS = ("model", "provider", "tokens_in", "tokens_out", "tokens_per_s", "latency_ms", "request_id")


def _session_usage(event: _Event) -> LogRecord | None:
    return event.make("session.usage", {name: event.payload.get(name) for name in _USAGE_FIELDS})


#: How a followed event becomes a log event: one translation per event type.
#: Progress rows (``task.progress``) have no log line (LOG-R16), and an event
#: with no entry here is left to the trace and the durable store, not the log
#: page. The per-look ``loop.skipped`` bookkeeping of every waiting issue is
#: left out too: the log page names silence in one ``idle`` line, not one
#: refused line per waiting issue each look (LOG-R7).
_TRANSLATIONS: dict[str, Callable[[_Event], LogRecord | None]] = {
    "loop.picked": _picked,
    "loop.failed": _failed,
    "delivery.ended": _ended,
    "pr.opened": _pr_opened,
    "pr.checks": _pr_checks,
    "pr.merged": _pr_merged,
    "branch.pushed": _branch_pushed,
    "session.usage": _session_usage,
}


def log_record_for(record: Record) -> LogRecord | None:
    """One followed event as the log page's catalogue event, or None to leave out.

    This fills only what the event carried and leaves the fields it did not
    learn as null, never guessed (LOG-R6). An event with no catalogue
    equivalent (a progress row, a lookalike dev-org bookkeeping event) is left
    out: the log gives a step no line for its progress (LOG-R16), and these
    events stay in the trace and the durable store that other readers use.
    """
    translate = _TRANSLATIONS.get(str(record.get("event_type") or ""))
    return None if translate is None else translate(_Event(record))


def log_store_writer() -> Callable[[Record], None]:
    """A best-effort writer that appends followed events to the log store.

    This is how `dev-org log` comes to show the live work (t-GH-726): each
    followed event is translated into the log page's catalogue event and
    stored, so the ``log`` command reads the same events as ``follow``. A
    record that has no catalogue equivalent or that the catalogue refuses is
    dropped silently, exactly as a failed trace or durable write (A28).
    """
    store = log_store()

    def writer(record: Record) -> None:
        with contextlib.suppress(LogError):
            translated = log_record_for(record)
            if translated is not None:
                store.append(translated)

    return writer


def delivery_event_sink(
    trace: pathlib.Path,
    durable: Callable[[Record], None] | None = None,
) -> Callable[[Record], None]:
    """A best-effort observation writer for the delivery runner's events (t-GH-459).

    The runner journals its preservation and reuse of an aborted attempt's work
    through this sink, appending each record to the ``trace`` file the loop and
    engine already write, so a preserved-and-reused delivery is observable in
    the follow trace. The same record reaches the log store and the durable
    store (the authoritative event sink), so the runner's own events never wait
    for a ``reconstruct`` (t-GH-619). ``durable`` is an optional already-built
    durable appender shared with the engine; when omitted the sink builds its
    own best-effort one. A trace or durable write failure never fails the
    delivery.
    """
    durable = durable_event_sink() if durable is None else durable
    log = log_store_writer()

    def sink(record: Record) -> None:
        try:
            with trace.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")
        except OSError:
            return
        log(record)
        if durable is not None:
            # A durable-log write never fails the delivery.
            with contextlib.suppress(Exception):
                durable(record)

    return sink


def durable_event_sink() -> Callable[[Record], None] | None:
    """A sink that appends each observed event to the durable log (#90).

    Best-effort and silent: if PostgreSQL is unreachable, events go only to
    the JSONL trace and the delivery continues. The sink is None (no durable
    write) when the database cannot be reached, so the caller never depends
    on it. Direct durable-store reach is hub-only (issue #211): without
    believable hub credentials no durable sink is built.
    """
    if not hub_credentialed():
        return None
    conn = None
    # No durable log reachable leaves conn as None.
    with contextlib.suppress(Exception):
        conn = psycopg.connect(require_hub_dsn())
    if conn is None:
        return None
    store = PostgresStore(conn)

    def sink(record: Record) -> None:
        # A durable-log write never fails the delivery.
        with contextlib.suppress(Exception):
            _append_durable(store, record)

    return sink


def _append_durable(store: PostgresStore, record: Record) -> None:
    """Append one record to the durable store, its task and attempt first."""
    task_id = str(record.get("task_id") or "")
    if task_id and store.get_task(task_id) is None:
        store.save_task(
            Task(
                id=task_id,
                organization_id=str(record.get("organization_id") or ""),
                project_id=str(record.get("project_id") or ""),
                title=str(record.get("title") or task_id),
            )
        )
    # Attribute the event to the run identity the record names (issue #193),
    # so the durable log keeps each attempt's history separate from the
    # task's other attempts; an event with no attempt stays task-scoped.
    attempt_id = str(record.get("attempt_id") or "")
    if task_id and attempt_id and store.get_attempt(attempt_id) is None:
        store.save_attempt(Attempt(id=attempt_id, task_id=task_id, status="running"))
    store.append_event(_event_from_trace(record, task_id=task_id, attempt_id=attempt_id))
