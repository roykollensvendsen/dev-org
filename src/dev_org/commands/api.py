"""The ``api`` command: serve the local API a session outside the hub calls.

``dev-org api serve`` runs on the operator's hub only. It opens the durable
store, wraps it in :class:`RestService`, and listens on a Unix socket only the
operator's user can open (issue #294). A session-profile process then reads
events and its inbox, and sends messages, through the socket with its issued
session token, never with the database password.
"""

from __future__ import annotations

import contextlib
import sys
from typing import TYPE_CHECKING

from dev_org import cli_errors
from dev_org.commands import durable_store
from dev_org.commands.answer import say_on_hub
from dev_org.policy.engine import PolicyEngine
from dev_org.profile import ProfileError, resolve_profile
from dev_org.rest.service import RestService
from dev_org.rest.socket_server import LocalApiServer
from dev_org.state import forms

if TYPE_CHECKING:
    import argparse


def api(args: argparse.Namespace) -> int:
    """Serve the local API on a Unix socket; refused outside the hub profile."""
    action = getattr(args, "action", None) or ""
    socket_path = getattr(args, "socket", None) or forms.api_socket_path()
    if action != "serve":
        sys.stdout.write(
            "dev-org api: the only action is 'serve' (dev-org api serve [--socket PATH])." + "\n"
        )
        return 2
    try:
        profile = resolve_profile()
    except ProfileError as error:
        sys.stdout.write(f"dev-org api: refused: {error}" + "\n")
        return 1
    if profile != "hub":
        sys.stdout.write(
            f"dev-org api: refused: only the operator's hub may serve the local API, not a {profile}." + "\n"
        )
        return 1
    store = durable_store.open_store()
    if store is None:
        raise cli_errors.log_unreadable()
    rest = RestService(store=store, policy=PolicyEngine(version="1.0", rules=[]), say_words=say_on_hub)
    with LocalApiServer(socket_path, rest) as server:
        sys.stdout.write(f"dev-org api: serving on {server.socket_path} (mode 600); Ctrl-C stops." + "\n")
        with contextlib.suppress(KeyboardInterrupt):
            server.serve_forever()
    return 0
