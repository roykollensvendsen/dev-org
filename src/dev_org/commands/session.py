"""The ``session`` command: read one delivery's engine transcript."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from dev_org import service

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
    store, or the work.
    """
    task_id = args.task_id or ""
    attempt_id = args.attempt_id or ""
    record = service._session_record_for_task(task_id, attempt_id or None)
    if not record or not record.get("session_id"):
        suffix = f" attempt {attempt_id} for" if attempt_id else "for"
        print(f"dev-org session: no engine session recorded {suffix} task {task_id}.")  # noqa: T201
        return 0
    if not service.transcript_supported(str(record["engine"])):
        # A second engine that cannot serve history must not masquerade as an
        # empty success; it reports its missing surface explicitly.
        print(  # noqa: T201
            f"dev-org session: transcript unavailable (offline) for engine {record['engine']}."
        )
        return 2
    scope = service._session_caller_scope(args)
    del args
    if scope is None:
        return 1  # the refusal message is already printed
    if not service._in_task_scope(scope, record):
        print(  # noqa: T201
            f"dev-org session: denied: caller {scope.actor_id} is outside the "
            f"project scope of task {task_id}."
        )
        return 1
    # The store path comes from the engine surface (ADR-DEV-015), never from
    # this command hardcoding the engine's storage location.
    history = service.SessionHistory(store=service.opencode_session_store())
    for line in history.render(cast("str", record["session_id"])):
        print(line)  # noqa: T201
    return 0
