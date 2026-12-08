"""The ``compare`` command: compare actors by workload measures."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import cli_shell, service

if TYPE_CHECKING:
    import argparse


def compare(args: argparse.Namespace) -> int:
    """Compare actors by workload measures, with the basis stated (issue #98).

    Renders each actor's volume, priority split, mean queue wait, and the
    complexity proxy (files changed per issue), separating activity from
    quality (A31). ``--hide`` drops a measure from every row without
    implying it is zero: the column is simply absent, and the basis line
    says what was hidden. Missing data is shown as unknown (None), never
    as zero. With ``--json`` the report is one object on stdout with
    ``"schema": "dev-org.compare.v1"``, and an error one
    ``dev-org.error.v1`` object on stderr (CLI-R35).
    """
    hide = args.hide.split(",") if args.hide else []
    as_json = bool(getattr(args, "json", False))
    store = service._durable_store(read_only=True)
    if store is None:
        error = service._log_unreadable()
        if as_json:
            return cli_shell.json_error(error)
        raise error
    rows = service.WorkView(store=store).compare()
    read_at = datetime.now(UTC)
    if as_json:
        hidden = sorted(set(hide) & {"volume", "priority", "wait", "complexity", "quality"})
        cli_shell.json_result(
            {
                "schema": "dev-org.compare.v1",
                "read_at": read_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "hide": hidden,
                "rows": rows,
            }
        )
        return 0
    _render_human(rows, _hide_text(hide))
    return 0


def _hide_text(hide: object) -> str:
    """The ``--hide`` value as one comma-joined string, or the empty string."""
    if isinstance(hide, list):
        return ",".join(hide)
    return str(hide or "")


def _render_human(rows: list[dict[str, object]], hide: str) -> None:
    """The human view: one line per actor, with the hidden set named."""
    hidden = sorted(set(hide.split(",")) & {"volume", "priority", "wait", "complexity", "quality"})
    if not rows:
        print("dev-org compare: no actors recorded yet.")  # noqa: T201
        return
    header = f"dev-org compare: {len(rows)} actor(s)"
    if hidden:
        header += " (hidden: " + ", ".join(hidden) + ")"
    print(header)  # noqa: T201
    for row in rows:
        roles = row["roles"]
        roles_text = ",".join(roles) if isinstance(roles, list) else ""
        parts: list[str] = [f"agent={row['agent_id']}", f"roles={roles_text}"]
        if "volume" not in hidden:
            parts.append(f"volume={row['volume']}")
        if "priority" not in hidden:
            prio = row["by_priority"]
            p0 = prio["P0"] if isinstance(prio, dict) else "?"
            p1 = prio["P1"] if isinstance(prio, dict) else "?"
            p2 = prio["P2"] if isinstance(prio, dict) else "?"
            parts.append(f"P0={p0} P1={p1} P2={p2}")
        if "wait" not in hidden:
            wait = row["wait_seconds"]
            parts.append(f"wait={wait}s" if wait is not None else "wait=unknown")
        if "complexity" not in hidden:
            files = row["files_per_issue"]
            parts.append(f"files/issue={files}" if files is not None else "files/issue=unknown")
        if "quality" not in hidden:
            parts.append(f"done={row['completed']} fail/interrupt={row['failed_or_interrupted']}")
        print(f"  {' | '.join(parts)}")  # noqa: T201
    print(f"  basis: {rows[0]['basis']}")  # noqa: T201
