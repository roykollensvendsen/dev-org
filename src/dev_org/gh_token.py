"""Run one ``gh`` command, and mint a GitHub App installation token, outside the gateway.

Both are small and need nothing of the gateway: the runner is one
``subprocess.run``, and the token is a signed JWT exchanged over two REST
calls. Kept here, a module that only runs ``gh`` as the app no longer reaches
every module the gateway reaches (issue #5480). ``GitHubClient`` mints its
token through :func:`mint` too, so there is one implementation.
"""

from __future__ import annotations

import http.client
import json
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import jwt

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

#: The only host the default token exchange speaks to.
API_HOST = "api.github.com"

#: HTTP's first error status.
_FIRST_ERROR = 400


def run_gh(
    command: Sequence[str], *, env: Mapping[str, str] | None = None, timeout: float = 30
) -> subprocess.CompletedProcess[str]:
    """Run one ``gh`` command (its absolute path first) with ``env``, never raising on its exit code."""
    return subprocess.run(  # noqa: S603 - gh with our own arguments
        list(command),
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
        env=None if env is None else dict(env),
    )


def make_jwt(app_id: int, private_key: str) -> str:
    """A short-lived JWT for the app, signed with its private key."""
    now = int(time.time())
    signed: str = jwt.encode(
        {"iat": now - 60, "exp": now + 540, "iss": str(app_id)}, private_key, algorithm="RS256"
    )
    return signed


def mint(repo: str, *, make: Callable[[], str], call: Callable[[str, str, str], Mapping[str, Any]]) -> str:
    """Exchange the app's JWT for an installation token on ``repo``.

    ``make`` signs a fresh JWT and ``call`` sends one authorised REST call;
    find the repository's installation, then ask for its access token.
    """
    install_id = call("GET", f"/repos/{repo}/installation", make())["id"]
    if not isinstance(install_id, int):
        msg = "installation endpoint returned no numeric id"
        raise TypeError(msg)
    token = call("POST", f"/app/installations/{install_id}/access_tokens", make())["token"]
    if not isinstance(token, str):
        msg = "installation token endpoint returned no token string"
        raise TypeError(msg)
    return token


def _rest(method: str, path: str, token: str) -> Mapping[str, Any]:
    """Send one authorised call to api.github.com and return its JSON object."""
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "Authorization": f"Bearer {token}",
        "User-Agent": "dev-org",
    }
    conn = http.client.HTTPSConnection(API_HOST, timeout=30)
    try:
        conn.request(method, path, headers=headers)
        resp = conn.getresponse()
        body = resp.read().decode(errors="replace")
    finally:
        conn.close()
    if resp.status >= _FIRST_ERROR:
        msg = f"github api {method} https://{API_HOST}{path} -> {resp.status}: {body[:200]}"
        raise RuntimeError(msg)
    parsed = json.loads(body)
    if not isinstance(parsed, dict):
        msg = f"expected a JSON object from {path}, got {type(parsed).__name__}"
        raise TypeError(msg)
    return parsed


def installation_token(app_id: int, private_key_path: Path, repo: str) -> str:
    """The GitHub App's installation token for ``repo``, read from its key file."""
    key = Path(private_key_path).read_text()
    return mint(repo, make=lambda: make_jwt(app_id, key), call=_rest)
