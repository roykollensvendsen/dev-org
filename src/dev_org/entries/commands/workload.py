"""The ``workload`` command: show workload by role and agent."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.board.issues.work_view import WorkView
from dev_org.entries.cli import cli_shell, durable_store
from dev_org.service.loop import cli_errors

if TYPE_CHECKING:
    import argparse


def workload(args: argparse.Namespace) -> int:
    """Show workload by role and by agent, from the durable log (issue #97).

    Groups every stored attempt under its role and agent (set by the caller
    on dispatch and handover) and counts each status, so an operator sees
    how much work several agents sharing a role carry, and what one agent
    with several roles holds — including handed-over work. The rows come
    from the stored attempts' own role, agent, and status (the data each
    attempt records), never from guessing; an unknown identity keeps its defaults and
    is shown as such. With ``--json`` the report is one object on stdout
    with ``"schema": "dev-org.workload.v1"``, and an error one
    ``dev-org.error.v1`` object on stderr (CLI-R35).
    """
    as_json = bool(getattr(args, "json", False))
    store = durable_store.open_store(read_only=True)
    if store is None:
        error = cli_errors.log_unreadable()
        if as_json:
            return cli_shell.json_error(error)
        raise error
    rows = WorkView(store=store).workload()
    read_at = datetime.now(UTC)
    if as_json:
        cli_shell.json_result(
            {
                "schema": "dev-org.workload.v1",
                "read_at": read_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "rows": rows,
            }
        )
        return 0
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
