"""The dependency graph's rows in PostgreSQL (issue #1249).

The backlog's dependency graph is dev-org's own state: each edge
``source -> target`` ("source waits on target") is one row, and a node
with no edges is a row whose target is NULL, so a new process reads the
same graph back without reading GitHub. Saving replaces the whole graph in
one transaction, so a reader never sees half of a change.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping

    from psycopg import Connection, Cursor

GRAPH_TABLE = "devorg_dependency_edges"


def ensure_graph_table(cur: Cursor[Any]) -> None:
    """Create the edge table when it is missing (idempotent)."""
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS devorg_dependency_edges (
            source BIGINT NOT NULL,
            target BIGINT,
            position INTEGER NOT NULL
        )
        """
    )


def save_graph(conn: Connection[Any], edges: Mapping[int, tuple[int, ...]], *, commit: bool) -> None:
    """Replace the kept graph with ``edges``, one row per edge or bare node."""
    with conn.cursor() as cur:
        ensure_graph_table(cur)
        cur.execute("DELETE FROM devorg_dependency_edges")
        rows = [
            (source, target, position)
            for source, targets in edges.items()
            for position, target in enumerate(targets or (None,))
        ]
        if rows:
            cur.executemany(
                "INSERT INTO devorg_dependency_edges (source, target, position) VALUES (%s, %s, %s)",
                rows,
            )
    if commit:
        conn.commit()


def load_graph(conn: Connection[Any]) -> dict[int, tuple[int, ...]]:
    """The kept graph: each node with the nodes it waits on, in saved order."""
    edges: dict[int, list[int]] = {}
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass(%s)", (GRAPH_TABLE,))
        row = cur.fetchone()
        if row is None or row[0] is None:
            return {}
        cur.execute("SELECT source, target FROM devorg_dependency_edges ORDER BY source, position")
        for source, target in cur.fetchall():
            targets = edges.setdefault(int(source), [])
            if target is not None:
                targets.append(int(target))
    return {node: tuple(targets) for node, targets in edges.items()}
