"""``dev-org say`` on a client that is not the hub: the words go through the hub (CLI-R40).

A client holds a session token and never the log store's address or password,
so it hands the issue and the words to the hub's local socket. The hub runs
its own ``dev-org say`` and answers with the lines to print, or with the
refusal its command would give; this side prints the one or raises the other.
The hub checks the token, since only the hub keeps the ledger of issued ones,
so a token that was revoked or has ended (CLI-R41) is refused there.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from dev_org import cli_errors
from dev_org.cli_errors import Code, Exit
from dev_org.profile import hub_credentialed
from dev_org.state.local_api_client import request

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

#: The variable a client's session token is read from.
SESSION_VARIABLE = "DEVORG_SESSION_TOKEN"


def client_token(env: Mapping[str, str] | None = None) -> str | None:
    """The session token of a client that speaks through the hub, or None on the hub.

    The hub, and a node with its own token, say the words themselves.
    """
    env = dict(os.environ) if env is None else env
    if hub_credentialed(env) or env.get("DEVORG_NODE_TOKEN"):
        return None
    return env.get(SESSION_VARIABLE) or None


def said(lines: list[str]) -> dict[str, object]:
    """The hub's answer when the words were said: the lines the client prints."""
    return {"done": True, "lines": lines}


def refused(error: cli_errors.CliError) -> dict[str, object]:
    """The hub's answer when its ``dev-org say`` refused: the refusal, exit code included."""
    return {
        "done": False,
        "message": error.message,
        "why": error.why,
        "next": error.next,
        "exit": int(error.exit),
        "code": error.code.value,
    }


def say(number: str, text: str, *, token: str, path: Path, dry_run: bool) -> list[str]:
    """Hand the words for issue ``number`` to the hub at ``path``; return the lines to print.

    An unreachable hub changes nothing and exits 3 naming it; a refused token exits 4.
    """
    try:
        reply = request(path, "say", token, issue=number, text=text, dry_run=dry_run)
    except (OSError, ValueError) as error:
        raise cli_errors.unreachable(
            "nothing was said: the hub cannot be reached",
            why=f"the hub's socket {path} cannot be reached: {error}",
            next_step="start dev-org api serve on the hub, then say it again",
        ) from None
    if reply.get("refused"):
        raise cli_errors.not_allowed(
            "the hub refused your words",
            why=f"token check: {reply.get('error')}",
            next_step="ask the operator for a new session token",
        )
    result = reply.get("result")
    if not reply.get("ok") or not isinstance(result, dict):
        raise cli_errors.failed(
            "nothing was said through the hub",
            why=f"the hub's socket {path} answered: {reply.get('error') or 'no answer'}",
            next_step="dev-org doctor on the hub",
        )
    return _lines(result)


def _lines(result: dict[str, Any]) -> list[str]:
    """The lines of a said answer, or the hub's refusal raised as the same error."""
    if result.get("done"):
        return [str(line) for line in result.get("lines") or []]
    raise cli_errors.CliError(
        str(result.get("message") or "the hub did not say your words"),
        why=result.get("why"),
        next_step=result.get("next"),
        exit_code=Exit(int(result.get("exit") or Exit.FAILED)),
        code=Code(str(result.get("code") or Code.FAILED.value)),
    )


__all__ = ["client_token", "refused", "said", "say"]
