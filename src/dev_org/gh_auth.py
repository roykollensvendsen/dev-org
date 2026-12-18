"""The GitHub App's token for the loop's own ``gh`` calls and its ``git`` pushes.

A hub on another machine has only the app's key, never the owner's ``gh``
login (ADR-DEV-030). How ``gh`` is run with that token belongs to the
gateway, in ``dev_org.gateway.gh_run`` (issue #1659); this module keeps the
name the loop and the commands call it by, and the token a delivery's own
``git push`` carries (issue #1359).
"""

from __future__ import annotations

from dev_org.gateway import gh_run

__all__ = ["app_token", "gh_env", "git_token", "run_gh", "token_env"]

app_token = gh_run.app_token
gh_env = gh_run.gh_env
run_gh = gh_run.run_gh
token_env = gh_run.token_env


def git_token(repo: str) -> str:
    """The token a delivery's own ``git push`` and ``git fetch`` carry (issue #1359).

    Chosen as for ``gh``: a token in the environment wins, else the app's
    installation token, else empty, and git then fails without a prompt.
    """
    return token_env(lambda: app_token(repo)).get("GH_TOKEN", "")
