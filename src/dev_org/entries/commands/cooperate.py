"""The ``cooperate`` command: run one composed cooperation recipe."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.run.sessions.comm import SessionComms
from dev_org.entries.cli import durable_store
from dev_org.service.loop import cli_errors

if TYPE_CHECKING:
    import argparse

    from dev_org.foundation.state.models import Task


def cooperate(args: argparse.Namespace) -> int:
    """Run one composed cooperation recipe and print its evidence (t-GH-209).

    ``compose: cooperate`` — the composed primitive: role A (on a session and
    node) asks role B (on another session and node), B reads and answers, and
    a lesson is shared into the experience memory. The printed evidence — the
    message ids, delivery statuses, the thread, and the shared knowledge —
    lets the whole cooperation be reproduced and verified, not assumed.
    """
    store = durable_store.open_store()
    if store is None:
        raise cli_errors.log_unreadable()
    task_id = args.task_id or ""
    task = store.get_task(task_id)
    if task is None:
        print(f"dev-org cooperate: no task {task_id} in the durable log.")  # noqa: T201
        return 0
    _print_evidence(_run_recipe(SessionComms(store=store), task, args))
    return 0


def _run_recipe(comm: SessionComms, task: Task, args: argparse.Namespace) -> dict[str, object]:
    """Run the recipe on ``task`` with the typed options, each left-out one filled in."""
    return comm.cooperate(
        task=task,
        asker_role=_typed_or(args.asker_role, "worker"),
        asker_session_id=_typed_or(args.asker_session),
        answerer_role=_typed_or(args.answerer_role, "maintainer"),
        answerer_session_id=_typed_or(args.answerer_session),
        question=_typed_or(args.question),
        answer=_typed_or(args.answer),
        knowledge_problem=_typed_or(args.knowledge_problem),
        knowledge_approach=_typed_or(args.knowledge_approach),
        node_a=_typed_or(args.node_a, "node-local"),
        node_b=_typed_or(args.node_b, "node-local"),
    )


def _typed_or(typed: str | None, default: str = "") -> str:
    """The option's value, or ``default`` when it was left out or empty."""
    return typed or default


def _print_evidence(evidence: dict[str, object]) -> None:
    """Print what lets a reader reproduce and check the exchange."""
    print(  # noqa: T201
        f"dev-org cooperate: {evidence['question_id']} -> {evidence['answer_id']}"
    )
    print(f"  statuses: {evidence['statuses']}")  # noqa: T201
    print(f"  thread: {evidence['thread']}")  # noqa: T201
    print(f"  shared knowledge: {evidence['knowledge_id']}")  # noqa: T201
