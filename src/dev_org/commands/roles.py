"""The ``roles`` command: resolve a role address to its live sessions."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import service

if TYPE_CHECKING:
    import argparse


def roles_cmd(args: argparse.Namespace) -> int:
    """Resolve a role address to its current live sessions (t-GH-209).

    ``session: roles`` — the role-unambiguity step (specification section 2):
    a message reaches a role even when the worker holding it changes. A
    revoked session is no longer current and is excluded.
    """
    role = args.role or ""
    del args
    store = service._durable_store(read_only=True)
    if store is None:
        print("dev-org roles: durable log unreachable; nothing to show.")  # noqa: T201
        return 0
    comm = service.SessionComms(store=store)
    sessions = comm.resolve(role=role)
    if not sessions:
        print(f"dev-org roles: no live session holds role {role}.")  # noqa: T201
        return 0
    print(f"dev-org roles: {len(sessions)} live session(s) for role {role}")  # noqa: T201
    for session in sessions:
        print(f"  {session.id} {session.actor_id} {session.client_type}")  # noqa: T201
    return 0
