"""The ``knowledge`` command: share or query durable knowledge."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.run.sessions.comm import SessionComms
from dev_org.entries.cli import durable_store
from dev_org.foundation.support.knowledge.memory import KnowledgeProposal, ScopeRefusedError
from dev_org.service.loop import cli_errors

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
    store = durable_store.open_store()
    if store is None:
        raise cli_errors.log_unreadable()
    comm = SessionComms(store=store)
    if args.action == "share":
        return _share(comm, args)
    return _query(comm, args)


def _share(comm: SessionComms, args: argparse.Namespace) -> int:
    """Store the typed lesson and say which record it became."""
    record = comm.share(proposal=_proposal(args))
    print(f"dev-org knowledge: shared {record.id} ({record.scope}) for task {record.task_id}.")  # noqa: T201
    return 0


def _proposal(args: argparse.Namespace) -> KnowledgeProposal:
    """The typed lesson, with a default for each value left out."""
    return KnowledgeProposal(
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


def _query(comm: SessionComms, args: argparse.Namespace) -> int:
    """Print the lessons the worker may see, or why the lookup is refused."""
    role = args.role or "worker"
    try:
        found = comm.query(
            roles=frozenset({role}),
            project_id=args.project_id,
            authorized_projects=_authorized_projects(args.authorized_projects),
        )
    except ScopeRefusedError as error:
        print(f"dev-org knowledge: {error}")  # noqa: T201
        return 1
    records = [*found.role_records, *found.project_records, *found.organization_records]
    if not records:
        print(f"dev-org knowledge: no records for role {role}.")  # noqa: T201
        return 0
    print(f"dev-org knowledge: {len(records)} record(s) for role {role}")  # noqa: T201
    for record in records:
        print(f"  {record.scope} {record.problem}: {record.approach[:60]}")  # noqa: T201
    return 0


def _authorized_projects(typed: str | None) -> frozenset[str]:
    """The projects in a comma-separated list; none when nothing was typed."""
    return frozenset(project for project in (typed or "").split(",") if project)
