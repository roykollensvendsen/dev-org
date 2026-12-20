"""Journal records from loop, delivery and merge events (slice S8, issue #1935).

The loop and the deliveries journal in the follow vocabulary; this module
turns each event into the log page's catalogue record, and appends it to the
log store, the follow trace and the durable store. Every write is
best-effort: a failed journal write never fails the loop or the delivery.
"""

from __future__ import annotations

import contextlib
import json
import re
from datetime import datetime
from typing import TYPE_CHECKING

import psycopg

from dev_org import hub_log, settings
from dev_org.core.log import FileLogStore, LogError, LogRecord, make_record
from dev_org.follow.trace import _event_from_trace
from dev_org.profile import hub_credentialed, require_hub_dsn
from dev_org.state.models import Attempt, Task
from dev_org.state.pg_store import PostgresStore

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable


def trace_path() -> pathlib.Path:
    """The loop's own trace file, read from the config folder at call time."""
    return settings.CONFIG_DIR / "follow.jsonl"


def log_store(place: str | pathlib.Path | None = None) -> FileLogStore:
    """The one log store, from the one log setting (LOG-R2, LOG-R9).

    This composition root (ADR-DEV-013) chooses the concrete store: the
    core contract in :mod:`dev_org.core.log` knows the record shape, the
    closed catalogue and the order, never where the store lives. The
    place comes from ``place``, else the ``DEVORG_LOG_DIR`` setting,
    else the operator default; a ``[log] copy`` setting copies it (t-GH-913).
    A test writer is refused at the operator's place by the store itself.
    """
    return hub_log.log_store(place)


#: The one project the log store records are written for. The log page shows
#: one project (OD-LOG-6); dev-org delivers on its own repository.
_LOGGED_PROJECT = "roykollensvendsen/dev-org"

#: How a followed event becomes a log event: the catalogue name. Progress
#: rows (``task.progress``) have no log line (LOG-R16), and an event with no
#: entry here is left to the trace and the durable store, not the log page.
#: The per-look ``loop.skipped`` bookkeeping of every waiting issue is left
#: out too: the log page names silence in one ``idle`` line, not one refused
#: line per waiting issue each look (LOG-R7).
_LOG_EVENT_MAP: dict[str, str] = {
    "loop.picked": "delivery.picked",
    "loop.failed": "delivery.finished",
    "delivery.ended": "delivery.finished",
    "pr.opened": "pr.opened",
    "pr.checks": "pr.checks",
    "pr.merged": "pr.merged",
    "branch.pushed": "branch.pushed",
    "session.usage": "session.usage",
}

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


def log_record_for(record: dict[str, object]) -> LogRecord | None:  # noqa: C901, PLR0911, PLR0912 - one branch per catalogue event
    """One followed event as the log page's catalogue event, or None to leave out.

    The loop and the deliveries journal in the follow vocabulary; the log page
    reads its own closed catalogue (LOG-R3). This translates one followed
    event into that catalogue's shape, filling only what the event carried and
    leaving the fields it did not learn as null, never guessed (LOG-R6). An
    event with no catalogue equivalent (a progress row, a lookalike dev-org
    bookkeeping event) is left out: the log gives a step no line for its
    progress (LOG-R16), and these events stay in the trace and the durable
    store that other readers use. ``None`` leaves the event out.
    """
    event_type = str(record.get("event_type") or "")
    target = _LOG_EVENT_MAP.get(event_type)
    if target is None or event_type == "task.progress":
        return None
    raw_payload = record.get("payload")
    payload: dict[str, object] = raw_payload if isinstance(raw_payload, dict) else {}
    issue = _issue_from_task(str(record.get("task_id") or ""))
    at = record_moment(record.get("occurred_at"))
    if target == "delivery.picked":
        title = payload.get("title")
        if not isinstance(title, str):
            title = str(record.get("title") or "")
        priority = payload.get("priority")
        if not isinstance(priority, int):
            priority = 0
        return make_record(
            "delivery.picked",
            _LOGGED_PROJECT,
            {"title": title, "priority": priority, "reason": "highest_priority"},
            issue=issue,
            occurred_at=at,
            text=title,
            details=(f"why: priority {priority}, ready, depends on nothing open",),
        )
    if target == "delivery.finished" and event_type == "delivery.ended":
        # The delivery's own one ``delivery.ended`` line (t-GH-851): every way a
        # delivery ended is journaled here in plain words, carrying the step, the
        # reason, the attempt and the PR (or that none was opened). The log page
        # draws it as one ``delivery.finished`` line naming the reason and, when
        # there is a pull request, that PR — so the watch shows that the delivery
        # gave up and, when it got further, what it left.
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
        return make_record(
            "delivery.finished",
            _LOGGED_PROJECT,
            {
                "outcome": "done" if payload.get("pr_opened") is True or pr is not None else "failed",
                "reason": reason,
                "duration_s": None,
                "used": {"engine_s": None, "tokens": None, "money": None},
                "kept": None,
                "next": None,
            },
            issue=issue,
            attempt=int(attempt) if isinstance(attempt, int) else None,
            occurred_at=at,
            details=tuple(details),
            claimed=("used",),
        )
    if target == "delivery.finished":
        reason = payload.get("reason")
        if not isinstance(reason, str) or reason not in _FINISHED_REASONS:
            reason = "no_change"
        return make_record(
            "delivery.finished",
            _LOGGED_PROJECT,
            {
                "outcome": "failed",
                "reason": reason,
                "duration_s": None,
                "used": {"engine_s": None, "tokens": None, "money": None},
                "kept": None,
                "next": None,
            },
            issue=issue,
            occurred_at=at,
            claimed=("used",),
        )
    if target == "pr.opened":
        pr = payload.get("pr")
        if not isinstance(pr, int):
            return None
        return make_record(
            "pr.opened",
            _LOGGED_PROJECT,
            {"pr": pr, "url": payload.get("url"), "draft": None, "labels": []},
            issue=issue,
            occurred_at=at,
        )
    if target == "pr.checks":
        pr = payload.get("pr")
        outcome = payload.get("outcome")
        if not isinstance(pr, int) or not isinstance(outcome, str):
            return None
        return make_record(
            "pr.checks",
            _LOGGED_PROJECT,
            {
                "pr": pr,
                "outcome": outcome,
                "passed": payload.get("passed"),
                "total": payload.get("total"),
                "duration_s": None,
                "failed": [],
                "commit": None,
            },
            issue=issue,
            occurred_at=at,
        )
    if target == "pr.merged":
        pr = payload.get("pr")
        # The loop's own merge pass hands the number as text, the delivery as
        # an integer; both are kept as a number when numeric, never guessed.
        if isinstance(pr, str):
            number = pr.removeprefix("GH-").removeprefix("#")
            pr = int(number) if number.isdigit() else pr
        commit = payload.get("merge_commit")
        if not isinstance(pr, int) or not isinstance(commit, str):
            return None
        return make_record(
            "pr.merged",
            _LOGGED_PROJECT,
            {"pr": pr, "merge_commit": commit, "by": "dev-org", "rule": "green_complete_unprotected"},
            issue=issue,
            occurred_at=at,
        )
    if target == "branch.pushed":
        branch = payload.get("branch")
        if not isinstance(branch, str):
            return None
        return make_record(
            "branch.pushed",
            _LOGGED_PROJECT,
            {"branch": branch, "commit": None, "rebased_at": None},
            issue=issue,
            occurred_at=at,
        )
    if target == "session.usage":
        return make_record(
            "session.usage",
            _LOGGED_PROJECT,
            {
                "model": payload.get("model"),
                "provider": payload.get("provider"),
                "tokens_in": payload.get("tokens_in"),
                "tokens_out": payload.get("tokens_out"),
                "tokens_per_s": payload.get("tokens_per_s"),
                "latency_ms": payload.get("latency_ms"),
                "request_id": payload.get("request_id"),
            },
            issue=issue,
            occurred_at=at,
        )
    return None


def log_store_writer() -> Callable[[dict[str, object]], None]:
    """A best-effort writer that appends followed events to the log store.

    This is how `dev-org log` comes to show the live work (t-GH-726): the loop
    and the deliveries journal in the follow vocabulary, and this writer
    translates each into the log page's catalogue event and stores it, so the
    ``log`` command reads the same events as ``follow``. A record that has no
    catalogue equivalent (a progress row) or that the catalogue refuses is
    dropped silently, exactly as a failed trace or durable write never fails
    the loop or the delivery (A28).
    """
    store = log_store()

    def writer(record: dict[str, object]) -> None:
        try:
            translated = log_record_for(record)
        except LogError:
            return
        if translated is None:
            return
        try:
            store.append(translated)
        except LogError:
            return

    return writer


def delivery_event_sink(
    durable: Callable[[dict[str, object]], None] | None = None,
    trace: pathlib.Path | None = None,
) -> Callable[[dict[str, object]], None]:
    """A best-effort observation writer for the delivery runner's events (t-GH-459).

    The runner journals its preservation and reuse of an aborted attempt's work
    (``attempt.preserved`` / ``attempt.reused``) through this sink, appending
    each record to the same ``follow.jsonl`` the loop and engine already write,
    so a preserved-and-reused delivery is observable in the follow trace. The
    records carry the runner's own ``task_id``/``attempt_id``, shaped exactly
    like the engine's, so they merge into one work-view row. The same record is
    also appended to the durable store (the authoritative event sink), so the
    runner's own events feed the durable log continuously and never wait for a
    ``reconstruct`` (t-GH-619). ``durable`` is an optional already-built durable
    appender shared with the engine so a delivery does not open extra
    connections; when omitted the sink builds its own best-effort one. The sink
    is best-effort: a trace or durable write failure never fails the delivery.
    ``trace`` is the follow trace the caller chose, else the settings' one.
    """
    trace = settings.CONFIG_DIR / "follow.jsonl" if trace is None else trace
    durable = durable_event_sink() if durable is None else durable
    log = log_store_writer()

    def sink(record: dict[str, object]) -> None:
        try:
            with trace.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")
        except OSError:
            return
        # The same event reaches the log store `dev-org log` reads, so the log
        # page shows the delivery's live work (t-GH-726); best-effort.
        log(record)
        if durable is not None:
            # A durable-log write never fails the delivery.
            with contextlib.suppress(Exception):
                durable(record)

    return sink


def durable_event_sink() -> Callable[[dict[str, object]], None] | None:
    """A sink that appends each observed event to the durable log (#90).

    Best-effort and silent: if PostgreSQL is unreachable, events go only to
    the JSONL trace and the delivery continues. The sink returns None (no
    durable write) when the database cannot be reached, so the caller never
    depends on it.

    Direct durable-store reach is hub-only (issue #211): without believable hub
    credentials no durable sink is built — event payloads fall back to the
    trace alone.
    """
    if not hub_credentialed():
        return None
    conn = None
    # No durable log reachable leaves the sink unbuilt.
    with contextlib.suppress(Exception):
        conn = psycopg.connect(require_hub_dsn())
    if conn is None:
        return None
    store = PostgresStore(conn)

    def sink(record: dict[str, object]) -> None:
        # A durable-log write never fails the delivery.
        with contextlib.suppress(Exception):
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
            # Attribute the event to the run identity the record names (issue
            # #193), so the durable log keeps each attempt's history separate
            # from the task's other attempts; an event with no attempt stays
            # task-scoped.
            attempt_id = str(record.get("attempt_id") or "")
            if task_id and attempt_id and store.get_attempt(attempt_id) is None:
                store.save_attempt(Attempt(id=attempt_id, task_id=task_id, status="running"))
            store.append_event(_event_from_trace(record, task_id=task_id, attempt_id=attempt_id))

    return sink
