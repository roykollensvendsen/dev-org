"""The ``compare`` command: compare actors by workload measures."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import service

if TYPE_CHECKING:
    import argparse


def compare(args: argparse.Namespace) -> int:
    """Compare actors by workload measures, with the basis stated (issue #98).

    Renders each actor's volume, priority split, mean queue wait, and the
    complexity proxy (files changed per issue), separating activity from
    quality (A31). ``--hide`` drops a measure from every row without
    implying it is zero: the column is simply absent, and the basis line
    says what was hidden. Missing data is shown as unknown (None), never
    as zero.
    """
    hide = args.hide.split(",") if args.hide else []
    del args
    store = service._durable_store(read_only=True)
    if store is None:
        print("dev-org compare: durable log unreachable; nothing to show.")  # noqa: T201
        return 0
    rows = service.WorkView(store=store).compare()
    if not rows:
        print("dev-org compare: no actors recorded yet.")  # noqa: T201
        return 0
    hidden = sorted(set(hide) & {"volume", "priority", "wait", "complexity", "quality"})
    print(f"dev-org compare: {len(rows)} actor(s){' (hidden: ' + ', '.join(hidden) + ')' if hidden else ''}")  # noqa: T201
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
    return 0
