"""When an answer GitHub cut short may be read again (issue #4935).

GitHub sometimes closes the connection before a long answer has arrived in
full; Python then raises ``http.client.IncompleteRead``. A call that only
reads (a GET, or a GraphQL query) is safe to send again. A write (a POST,
PATCH or DELETE, or a GraphQL mutation) is not: it may already have taken
effect, and GitHub offers no idempotency key to make a second send harmless.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import urllib.request

READ_TRIES = 3
"""How many times a read-only call is sent before a short answer is final."""

_MUTATION = re.compile(r"\bmutation\b")


def tries_for(req: urllib.request.Request) -> int:
    """How many times this call may be sent: several for a read, once for a write."""
    return READ_TRIES if _reads_only(req) else 1


def _reads_only(req: urllib.request.Request) -> bool:
    method = req.get_method()
    if method == "GET":
        return True
    if method != "POST" or not req.full_url.endswith("/graphql"):
        return False
    return not _is_mutation(req.data)


def _is_mutation(data: object) -> bool:
    """Whether a GraphQL body may write; anything unreadable counts as a write."""
    if not isinstance(data, bytes):
        return True
    try:
        body = json.loads(data)
    except ValueError:
        return True
    query = body.get("query") if isinstance(body, dict) else None
    return not isinstance(query, str) or bool(_MUTATION.search(query))


def cut_short_message(req: urllib.request.Request, tries: int) -> str:
    """The error text for an answer still cut short after every allowed try."""
    return f"github api {req.get_method()} {req.full_url}: answer cut short (tries: {tries})"
