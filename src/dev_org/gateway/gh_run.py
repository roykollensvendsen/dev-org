"""The gateway's way of running ``gh``: as the GitHub App, not as whoever is logged in.

A hub on another machine has only the app's key, never the owner's ``gh``
login (ADR-DEV-030). The adapter already hands ``gh`` an installation token;
``run_gh`` does the same for the plain ``gh`` reads of the gateway, the loop
and the commands, so they work where ``gh auth login`` was never run (issue
#1335). A token already in the environment wins, as in the adapter; without
one and without the app's key, ``gh`` keeps its own login.

This lived in ``dev_org.gh_auth``, which imported the adapter while the
gateway imported it back; the gateway now owns how it calls ``gh`` (issue
#1659).
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING

import jwt

from dev_org.gateway.github import GitHubAdapter

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

#: How long a minted installation token is reused; GitHub keeps it for an hour.
TOKEN_REUSE_SECONDS = 45 * 60

#: Minted tokens by repository, with the time each was minted.
_minted: dict[str, tuple[float, str]] = {}


def _no_app_key() -> tuple[str | None, Path]:
    return None, Path()


#: Where the app's id and key file come from. The gateway does not read the
#: operator's settings itself (they sit in a higher layer); ``dev_org.gh_auth``
#: hands in its reader with ``use_credentials`` when it is imported.
_credentials: list[Callable[[], tuple[str | None, Path]]] = [_no_app_key]


def use_credentials(read: Callable[[], tuple[str | None, Path]]) -> None:
    """Take the app's id and key file from ``read`` for every later token."""
    _credentials[0] = read


def token_env(mint: Callable[[], str], environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment for one ``gh`` call, with ``GH_TOKEN`` set when a token exists.

    ``GH_TOKEN`` or ``GITHUB_TOKEN`` from the environment wins; otherwise
    ``mint`` is asked, and an empty answer leaves ``gh`` to its own login.
    """
    env = dict(os.environ if environ is None else environ)
    token = env.get("GH_TOKEN") or env.get("GITHUB_TOKEN") or mint()
    if token:
        env["GH_TOKEN"] = token
    return env


def app_token(repo: str) -> str:
    """The app's installation token for ``repo``, or empty when the hub has no app key.

    A token is reused for most of its hour, so a loop that reads the board
    every few minutes does not ask GitHub for a new one on every read.
    """
    now = time.monotonic()
    cached = _minted.get(repo)
    if cached is not None and now - cached[0] < TOKEN_REUSE_SECONDS:
        return cached[1]
    app_id, pem_file = _credentials[0]()
    if not app_id or not pem_file.exists():
        return ""
    adapter = GitHubAdapter(app_id=int(app_id), private_key_path=pem_file, repo=repo)
    try:
        token = adapter.installation_token()
    except OSError, RuntimeError, TypeError, ValueError, KeyError, jwt.PyJWTError:
        # A failed exchange leaves gh to its own login; gh's own error then
        # says why the read failed, as it did before the app token existed.
        return ""
    _minted[repo] = (now, token)
    return token


def gh_env(repo: str) -> dict[str, str]:
    """The environment a ``gh`` call against ``repo`` runs with."""
    return token_env(lambda: app_token(repo))


def run_gh(command: Sequence[str], *, repo: str, timeout: float = 30) -> subprocess.CompletedProcess[str]:
    """Run one ``gh`` command (its absolute path first) as the app, never raising on its exit code."""
    return subprocess.run(  # noqa: S603 - gh with our own arguments
        list(command),
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
        env=gh_env(repo),
    )
