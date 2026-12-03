"""The ``workload`` command: show workload by role and agent."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import service

if TYPE_CHECKING:
    import argparse


def workload(args: argparse.Namespace) -> int:
    """Show workload by role and by agent, from the durable log (issue #97).

    Groups every stored attempt under its role and agent (set by the caller
    on dispatch and handover) and counts each status, so an operator sees
    how much work several agents sharing a role carry, and what one agent
    with several roles holds — including handed-over work. The rows come
    from the stored attempts' own role, agent, and status (issue #97's data
    basis), never from guessing; an unknown identity keeps its defaults and
    is shown as such.
    """
    del args
    store = service._durable_store(read_only=True)
    if store is None:
        print("dev-org workload: durable log unreachable; nothing to show.")  # noqa: T201
        return 0
    rows = service.WorkView(store=store).workload()
    if not rows:
        print("dev-org workload: no attempts recorded yet.")  # noqa: T201
        return 0
    print(f"dev-org workload: {len(rows)} role/agent group(s)")  # noqa: T201
    for row in rows:
        statuses = row["statuses"]
        counts = " ".join(f"{k}={v}" for k, v in statuses.items()) if isinstance(statuses, dict) else ""
        print(  # noqa: T201
            f"  {row['role']}/{row['agent_id']:<12} total={row['total']} "
            f"handed_over={row['handed_over']} [{counts}]"
        )
    return 0
