"""What the engine did, written to the trace and the durable event sink.

The ACP adapter observes a delivery (a session starting, the working tree
changing, a commit landing) and journals each observation. These functions
write that journal; they need only the task, the workspace and where the
records go, never the adapter itself.
"""

from __future__ import annotations

import shutil
import subprocess as sp
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.foundation.state.trace_file import append_record

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from dev_org.foundation.state.models import Task

Snapshots = list[dict[str, object]]


@dataclass(frozen=True)
class TraceTarget:
    """Where one engine's records go, and whose they are.

    ``source`` is the engine's name; ``attempt_id`` the running attempt's
    own identity when one is active (issue #193).
    """

    source: str
    trace_path: Path | None = None
    event_sink: Callable[[dict[str, object]], None] | None = None
    attempt_id: str | None = None


def _task_record(
    target: TraceTarget, task: Task, event_type: str, occurred_at: datetime
) -> dict[str, object]:
    """The fields every record carries: the task's real ids, never invented scope."""
    return {
        "event_type": event_type,
        "task_id": task.id,
        "title": task.title,
        "organization_id": task.organization_id,
        "project_id": task.project_id,
        "source": target.source,
        "occurred_at": occurred_at.isoformat(),
    }


def record_sent_on(target: TraceTarget, task: Task, reason: str) -> None:
    """Journal that dev-org sent an engine on after it ended its turn early (issue #3367)."""
    record = _task_record(target, task, "task.progress", datetime.now(UTC))
    record["payload"] = {"sent_on": reason}
    record_event(target, record)


def record_progress(
    target: TraceTarget, snapshots: Snapshots, task: Task, workspace: str, status: str
) -> None:
    """Journal one observed working-tree snapshot for a task.

    Only files the engine actually touched are kept; the listing is
    bounded so a journal cannot grow without limit while a long delivery
    waits.
    """
    files = [line.split()[-1] if line.split() else "" for line in status.splitlines() if line.strip()]
    observed_at = datetime.now(UTC)
    snapshot: dict[str, object] = {
        "files_changed": len(files),
        "files": files[:20],  # bounded: the journal stays small
        "observed_at": observed_at.isoformat(),
        "workspace": workspace,
    }
    snapshots.append(snapshot)
    record = _task_record(target, task, "task.progress", observed_at)
    record["payload"] = {
        "files_changed": snapshot["files_changed"],
        "files": snapshot["files"],
        # The engine claims this itself; the view must present
        # it as agent-reported, never as verified (§8.2).
        "agent_reported": True,
    }
    record_event(target, record)


def record_session(
    target: TraceTarget, snapshots: Snapshots, task: Task, workspace: str, session_id: str | None = None
) -> None:
    """Journal the session as started, so startup is not a black box.

    ``session_id`` is the engine's own session id (issue #155): carried
    in the event payload, it is the durable task -> session mapping the
    drill-in view reads to show the engine's own history. An engine that
    gives no id, or a blank one, is recorded as null: the field is always
    there and never made up (DEL-R44, issue #6290).
    """
    observed_at = datetime.now(UTC)
    snapshots.append(
        {"session_started": True, "observed_at": observed_at.isoformat(), "workspace": workspace}
    )
    payload: dict[str, object] = {
        "session_started": True,
        "agent_reported": True,
        "engine_session_id": (session_id or "").strip() or None,
    }
    record = _task_record(target, task, "session.started", observed_at)
    record["payload"] = payload
    record_event(target, record)


def _commit_subject(workspace: str, commit_sha: str) -> str:
    """The commit's own subject line, or empty when git cannot say."""
    try:
        found = shutil.which("git")
        if found is None:
            return ""
        done = sp.run(  # noqa: S603 - git with our own arguments
            [found, "log", "-1", "--format=%s", commit_sha],
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except OSError:
        return ""  # a best-effort label; the sha is still the fact
    return done.stdout.strip()


def record_commit(
    target: TraceTarget, snapshots: Snapshots, task: Task, workspace: str, commit_sha: str
) -> None:
    """Journal one commit the engine made itself, as verified progress.

    The commit subject is the engine's own intent-first words, and the sha
    is the verified fact.
    """
    subject = _commit_subject(workspace, commit_sha) or commit_sha[:12]
    observed_at = datetime.now(UTC)
    snapshots.append(
        {
            "commit": commit_sha,
            "commit_subject": subject,
            "observed_at": observed_at.isoformat(),
            "workspace": workspace,
        }
    )
    record = _task_record(target, task, "task.progress", observed_at)
    record["payload"] = {"commit": commit_sha, "commit_subject": subject, "agent_reported": True}
    record_event(target, record)


def record_event(target: TraceTarget, record: dict[str, object]) -> None:
    """Record one observed event to every configured sink.

    The JSONL trace and the durable event sink (issue #90) both receive the
    same record. Each sink is best-effort: a write failure must never fail
    the delivery it is only reporting on.
    """
    if target.attempt_id and not record.get("attempt_id"):
        record["attempt_id"] = target.attempt_id
    if target.trace_path is not None:
        append_trace(target.trace_path, record)
    if target.event_sink is not None:
        try:
            target.event_sink(record)
        except Exception:  # noqa: BLE001 - a durable-log failure never fails the delivery
            return


def append_trace(path: Path, record: dict[str, object]) -> None:
    """Append one JSON line to the trace file, creating it if needed."""
    try:
        append_record(path, record)
    except OSError:
        # The trace is best-effort observability: a write failure must
        # never fail the delivery it is only reporting on.
        return
