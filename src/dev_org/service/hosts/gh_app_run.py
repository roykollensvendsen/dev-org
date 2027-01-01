"""Run the loop's own ``gh`` calls as the GitHub App.

``gh_auth`` chooses the token and ``gh_token`` runs ``gh`` and mints it; this
module joins the two (issue #5308). Neither part is the gateway's, so the
callers of this module do not reach the gateway either (issue #5480).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.foundation.support import gh_token
from dev_org.service import settings
from dev_org.service.hosts import gh_auth

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Sequence


def _mint(repo: str) -> str:
    """Exchange the hub's app key for a token on ``repo``, or empty without a key."""
    app_id = settings.read_key("GITHUB_APP_ID")
    if not app_id or not settings.PEM_FILE.exists():
        return ""
    return gh_token.installation_token(int(app_id), settings.PEM_FILE, repo)


def app_token(repo: str) -> str:
    """The app's installation token for ``repo``, or empty when the hub has no app key."""
    return gh_auth.app_token(repo, lambda: _mint(repo))


def gh_env(repo: str) -> dict[str, str]:
    """The environment a ``gh`` call against ``repo`` runs with."""
    return gh_auth.token_env(lambda: app_token(repo))


def git_token(repo: str) -> str:
    """The token a delivery's own ``git push`` and ``git fetch`` carry (issue #1359).

    Chosen as for ``gh``: a token in the environment wins, else the app's
    installation token, else empty, and git then fails without a prompt.
    """
    return gh_env(repo).get("GH_TOKEN", "")


def run_gh(command: Sequence[str], *, repo: str, timeout: float = 30) -> subprocess.CompletedProcess[str]:
    """Run one ``gh`` command (its absolute path first) as the app, never raising on its exit code."""
    return gh_token.run_gh(command, env=gh_env(repo), timeout=timeout)
