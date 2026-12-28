"""Run the loop's own ``gh`` calls as the GitHub App, not as whoever is logged in.

A hub on another machine has only the app's key, never the owner's ``gh``
login (ADR-DEV-030). The gateway's adapter already hands ``gh`` an
installation token; this module does the same for the plain ``gh`` reads of
the loop and the commands (the board read, closed dependencies,
``dev-org next``, ``ready-check``), so they work where ``gh auth login`` was
never run (issue #1335). A token already in the environment wins, as in the
adapter; without one and without the app's key, ``gh`` keeps its own login.

This module only chooses the token. The caller hands it the token source,
the gateway's exchange of the app's key, so it imports nothing from the
gateway (issue #5308); ``gh_app_run`` runs ``gh`` with what it builds.
"""

from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING

import jwt

from dev_org import settings

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    #: Exchanges the app's id and key for an installation token on one repository.
    InstallationToken = Callable[[int, Path, str], str]

#: How long a minted installation token is reused; GitHub keeps it for an hour.
TOKEN_REUSE_SECONDS = 45 * 60

#: Minted tokens by repository, with the time each was minted.
_minted: dict[str, tuple[float, str]] = {}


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


def app_token(repo: str, installation_token: InstallationToken) -> str:
    """The app's installation token for ``repo``, or empty when the hub has no app key.

    A token is reused for most of its hour, so a loop that reads the board
    every few minutes does not ask GitHub for a new one on every read.
    """
    now = time.monotonic()
    cached = _minted.get(repo)
    if cached is not None and now - cached[0] < TOKEN_REUSE_SECONDS:
        return cached[1]
    app_id = settings.read_key("GITHUB_APP_ID")
    if not app_id or not settings.PEM_FILE.exists():
        return ""
    try:
        token = installation_token(int(app_id), settings.PEM_FILE, repo)
    except OSError, RuntimeError, TypeError, ValueError, KeyError, jwt.PyJWTError:
        # A failed exchange leaves gh to its own login; gh's own error then
        # says why the read failed, as it did before the app token existed.
        return ""
    _minted[repo] = (now, token)
    return token


def gh_env(repo: str, installation_token: InstallationToken) -> dict[str, str]:
    """The environment a ``gh`` call against ``repo`` runs with."""
    return token_env(lambda: app_token(repo, installation_token))
