"""The log read by a client that is not the hub: through the hub's socket (CLI-R40).

A session holds a token, never the log store's address or password. It asks
the hub's local socket for the records ``dev-org log`` prints, a page at a
time, and the log command prints them as the hub would. When the socket
cannot be reached the answer is exit 3 with the socket named (CLI-R18);
when the hub refuses the token it is exit 4. Neither prints an empty log.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org import cli_shell
from dev_org.core.log_door import LogRecord
from dev_org.local_api_client import request
from dev_org.state import forms

if TYPE_CHECKING:
    from pathlib import Path

#: How many records one request asks for; the hub gives at most this many.
PAGE = 500


def read_records(token: str, socket_path: Path | None = None) -> list[LogRecord]:
    """Every record of the hub's log page, oldest first, read through its socket."""
    path = forms.api_socket_path() if socket_path is None else socket_path
    records: list[LogRecord] = []
    while True:
        page = _page(path, token, start=len(records))
        records.extend(LogRecord.from_dict(item) for item in page if isinstance(item, dict))
        if len(page) < PAGE:
            return records


def _page(path: Path, token: str, *, start: int) -> list[Any]:
    """One page of records from ``start``, or the error that stops the read."""
    try:
        reply = request(path, "events", token, log=True, start=start, limit=PAGE)
    except (OSError, ValueError) as error:
        raise cli_shell.unreachable(
            "the log cannot be read through the hub",
            why=f"the hub's socket {path} cannot be reached: {error}",
            next_step="start dev-org api serve on the hub, then: dev-org log",
        ) from None
    if reply.get("refused"):
        raise cli_shell.not_allowed(
            "the hub refused to show the log",
            why=f"token check: {reply.get('error')}",
            next_step="ask the operator for a session token from dev-org login",
        )
    result = reply.get("result")
    if not reply.get("ok") or not isinstance(result, list):
        raise cli_shell.unreachable(
            "the log cannot be read through the hub",
            why=f"the hub's socket {path} answered: {reply.get('error') or 'no records'}",
            next_step="dev-org doctor on the hub",
        )
    return result
