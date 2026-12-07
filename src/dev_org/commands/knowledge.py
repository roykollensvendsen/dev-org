"""The ``knowledge`` command: share or query durable knowledge."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import service
from dev_org.cli_shell import not_allowed

if TYPE_CHECKING:
    import argparse


def knowledge(args: argparse.Namespace) -> int:
    """Share or query a durable knowledge item (t-GH-209).

    ``knowledge: share / query`` over the experience memory (section 8.6):
    ``share`` publishes a scoped fact or finding (``--scope``, ``--problem``,
    ``--approach``, and the scope's owner); ``query`` recalls role and project
    knowledge for a worker, with the timeline's access rules — a project the
    worker is not authorized for is refused (A56), never partially leaked.
    """
    store = service._durable_store()
    if store is None:
        raise service._log_unreadable()
    comm = service.SessionComms(store=store)
    if (args.action or "query") == "share":
        record = comm.share(
            proposal=service.KnowledgeProposal(
                scope=(args.scope or "project"),
                problem=args.problem or "",
                approach=args.approach or "",
                task_id=args.task_id or "",
                responsible=args.responsible or "worker",
                role_id=args.role_id,
                project_id=args.project_id,
                component=args.component,
                worker_id=args.worker_id,
            )
        )
        print(f"dev-org knowledge: shared {record.id} ({record.scope}) for task {record.task_id}.")  # noqa: T201
        return 0
    try:
        retrieval = comm.query(
            roles=frozenset({args.role or "worker"}),
            project_id=args.project_id,
            authorized_projects=(
                frozenset(p for p in args.authorized_projects.split(",") if p)
                if args.authorized_projects
                else frozenset()
            ),
        )
    except service.ScopeRefusedError as error:
        raise not_allowed(str(error), next_step="dev-org knowledge --help") from error
    records = (
        list(retrieval.role_records) + list(retrieval.project_records) + list(retrieval.organization_records)
    )
    if not records:
        print(f"dev-org knowledge: no records for role {args.role or 'worker'}.")  # noqa: T201
        return 0
    print(f"dev-org knowledge: {len(records)} record(s) for role {args.role or 'worker'}")  # noqa: T201
    for record in records:
        scope = record.scope
        print(f"  {scope} {record.problem}: {record.approach[:60]}")  # noqa: T201
    return 0
