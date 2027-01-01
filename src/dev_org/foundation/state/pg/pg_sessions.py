"""The registered client sessions' rows in PostgreSQL (issue #3111).

A client session is a registered connection of an actor in a role (issue
#96, A76). Each one is a row in ``devorg_sessions`` under its stable id.
This file saves and reads those rows; ``PostgresStore`` creates the table
and hands its session methods on to here.

A write takes ``commit``: true when the call is its own transaction, false
inside the store's ``atomic()`` block, which then owns the commit and the
rollback.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from dev_org.foundation.state.models import ClientSession

if TYPE_CHECKING:
    from psycopg import Connection


def save_session(conn: Connection[Any], session: ClientSession, *, commit: bool) -> None:
    """Persist a session under its id, replacing the row it had before."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO devorg_sessions (id, data, actor_id)
            VALUES (%s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data, actor_id = EXCLUDED.actor_id
            """,
            (session.id, _dump(session), session.actor_id),
        )
    if commit:
        conn.commit()


def get_session(conn: Connection[Any], session_id: str) -> ClientSession | None:
    """Return the stored client session, or None."""
    with conn.cursor() as cur:
        cur.execute("SELECT data FROM devorg_sessions WHERE id = %s", (session_id,))
        row = cur.fetchone()
    return ClientSession.model_validate(row[0]) if row else None


def sessions_for_actor(conn: Connection[Any], actor_id: str) -> list[ClientSession]:
    """Every session registered for an actor, in creation order."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT data FROM devorg_sessions WHERE actor_id = %s ORDER BY data->>'created_at'",
            (actor_id,),
        )
        return [ClientSession.model_validate(r[0]) for r in cur.fetchall()]


def sessions_for_role(conn: Connection[Any], role: str) -> list[ClientSession]:
    """Every live session registered for a role, in creation order.

    A revoked session is no longer current for the role (specification
    section 2), so it is filtered out here rather than returned as live.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT data FROM devorg_sessions WHERE data->>'role' = %s ORDER BY data->>'created_at'",
            (role,),
        )
        rows = cur.fetchall()
    sessions = [ClientSession.model_validate(row[0]) for row in rows]
    return [session for session in sessions if not session.revoked]


def _dump(session: ClientSession) -> str:
    """A session as its JSONB representation."""
    return json.dumps(session.model_dump(mode="json"), default=str)
