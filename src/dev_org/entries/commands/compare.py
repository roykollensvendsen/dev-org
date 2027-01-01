"""The ``compare`` command: compare actors by workload measures."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.board.issues.work_view import WorkView
from dev_org.entries.cli import cli_shell, durable_store
from dev_org.service.loop import cli_errors

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable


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
    store = durable_store.open_store(read_only=True)
    if store is None:
        error = cli_errors.log_unreadable()
        if as_json:
            return cli_shell.json_error(error)
        raise error
    rows = WorkView(store=store).compare()
    read_at = datetime.now(UTC)
    if as_json:
        hidden = sorted(_COLUMNS.keys() & set(hide))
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


def _volume(row: dict[str, object]) -> str:
    return f"volume={row['volume']}"


def _priority(row: dict[str, object]) -> str:
    split = row["by_priority"]
    counts = split if isinstance(split, dict) else dict.fromkeys(("P0", "P1", "P2"), "?")
    return f"P0={counts['P0']} P1={counts['P1']} P2={counts['P2']}"


def _wait(row: dict[str, object]) -> str:
    wait = row["wait_seconds"]
    return "wait=unknown" if wait is None else f"wait={wait}s"


def _complexity(row: dict[str, object]) -> str:
    files = row["files_per_issue"]
    return "files/issue=unknown" if files is None else f"files/issue={files}"


def _quality(row: dict[str, object]) -> str:
    return f"done={row['completed']} fail/interrupt={row['failed_or_interrupted']}"


# The columns ``--hide`` can name, in the order they are printed.
_COLUMNS: dict[str, Callable[[dict[str, object]], str]] = {
    "volume": _volume,
    "priority": _priority,
    "wait": _wait,
    "complexity": _complexity,
    "quality": _quality,
}


def _actor_line(row: dict[str, object], hidden: list[str]) -> str:
    """One actor's line: who it is, then every column that is not hidden."""
    roles = row["roles"]
    roles_text = ",".join(roles) if isinstance(roles, list) else ""
    shown = [column(row) for name, column in _COLUMNS.items() if name not in hidden]
    return "  " + " | ".join([f"agent={row['agent_id']}", f"roles={roles_text}", *shown])


def _render_human(rows: list[dict[str, object]], hide: str) -> None:
    """The human view: one line per actor, with the hidden set named."""
    hidden = sorted(_COLUMNS.keys() & set(hide.split(",")))
    if not rows:
        print("dev-org compare: no actors recorded yet.")  # noqa: T201
        return
    header = f"dev-org compare: {len(rows)} actor(s)"
    if hidden:
        header += " (hidden: " + ", ".join(hidden) + ")"
    print(header)  # noqa: T201
    for row in rows:
        print(_actor_line(row, hidden))  # noqa: T201
    print(f"  basis: {rows[0]['basis']}")  # noqa: T201
