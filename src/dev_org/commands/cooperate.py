"""The ``cooperate`` command: run one composed cooperation recipe."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import service
from dev_org.cli_shell import failed, resolve_task

if TYPE_CHECKING:
    import argparse


def cooperate(args: argparse.Namespace) -> int:
    """Run one composed cooperation recipe and print its evidence (t-GH-209).

    ``compose: cooperate`` — the composed primitive: role A (on a session and
    node) asks role B (on another session and node), B reads and answers, and
    a lesson is shared into the experience memory. The printed evidence — the
    message ids, delivery statuses, the thread, and the shared knowledge —
    lets the whole cooperation be reproduced and verified, not assumed.
    """
    store = service._durable_store()
    if store is None:
        raise service._log_unreadable()
    task_id = resolve_task(
        getattr(args, "issue_positional", None), getattr(args, "task_id", ""), command="cooperate"
    )
    task = store.get_task(task_id)
    if task is None:
        raise failed(
            f"no task {task_id} in the durable log",
            why="nothing was cooperated on",
            next_step="dev-org --help",
        )
    comm = service.SessionComms(store=store)
    evidence = comm.cooperate(
        task=task,
        asker_role=args.asker_role or "worker",
        asker_session_id=args.asker_session or "",
        answerer_role=args.answerer_role or "maintainer",
        answerer_session_id=args.answerer_session or "",
        question=args.question or "",
        answer=args.answer or "",
        knowledge_problem=args.knowledge_problem or "",
        knowledge_approach=args.knowledge_approach or "",
        node_a=args.node_a or "node-local",
        node_b=args.node_b or "node-local",
    )
    print(  # noqa: T201
        f"dev-org cooperate: {evidence['question_id']} -> {evidence['answer_id']}"
    )
    print(f"  statuses: {evidence['statuses']}")  # noqa: T201
    print(f"  thread: {evidence['thread']}")  # noqa: T201
    print(f"  shared knowledge: {evidence['knowledge_id']}")  # noqa: T201
    return 0
