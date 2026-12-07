"""The ``session`` command: read one delivery's engine transcript."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from dev_org import service
from dev_org.cli_shell import Exit, not_allowed, resolve_task, result, unreachable, usage

if TYPE_CHECKING:
    import argparse


def session(args: argparse.Namespace) -> int:
    """Drill into one delivery's engine session and see its history (#155).

    Reads the engine's own session store read-only and prints the session's
    transcript — the user mandate, the assistant's text, the tool calls — so
    an operator sees the delivery the way the engine experienced it,
    scrollable back. The session id for a task comes from the durable log's
    ``session.started`` event payload (``engine_session_id``, the authoritative
    task -> session mapping); the store is opened read-only, so the engine's
    ACP stdio is never disturbed.

    The read is scoped by identity and project: the caller must present an
    identity and a project (``--actor``, ``--project``, ``--role``,
    ``--org``), and a caller whose project is outside the task's own recorded
    scope is denied. An engine with no transcript surface (a second engine
    that only runs deliveries, not history) reports that explicitly as
    unavailable rather than printing an empty transcript.

    It is a read-only view (section 3): nothing here changes the board, the
    store, or the work. The three answers are told apart (CLI-R8): nothing
    recorded is a line on stdout with exit 0, an unreadable engine is exit 3,
    and a refused caller is exit 4.
    """
    task_id = resolve_task(
        getattr(args, "issue_positional", None), getattr(args, "task_id", ""), command="session"
    )
    attempt_id = getattr(args, "attempt_id", "") or ""
    if not task_id:
        raise usage("session needs a task", next_step="dev-org session --help")
    if service._durable_events() is None:
        # The log itself could not be read: that is "could not be read"
        # (exit 3), never the "there is nothing" below (CLI-R8).
        raise service._log_unreadable()
    record = service._session_record_for_task(task_id, attempt_id or None)
    if not record or not record.get("session_id"):
        suffix = f" attempt {attempt_id} for" if attempt_id else "for"
        result(f"no engine session recorded {suffix} task {task_id}.")
        return Exit.OK
    if not service.transcript_supported(str(record["engine"])):
        # A second engine that cannot serve history must not masquerade as an
        # empty success; it reports its missing surface explicitly.
        raise unreachable(
            "the transcript cannot be read",
            why=f"engine {record['engine']} has no transcript surface here",
            next_step=f"dev-org session --task {task_id}",
        )
    scope = service._session_caller_scope(args)
    del args
    if not service._in_task_scope(scope, record):
        raise not_allowed(
            f"you may not read the transcript of {task_id}",
            why="the caller's project is outside the task's project scope",
            next_step="on the hub, run this as the operator",
        )
    # The store path comes from the engine surface (ADR-DEV-015), never from
    # this command hardcoding the engine's storage location.
    history = service.SessionHistory(store=service.opencode_session_store())
    for line in history.render(cast("str", record["session_id"])):
        result(line)
    return Exit.OK
