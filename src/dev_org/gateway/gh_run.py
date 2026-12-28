"""Run one ``gh`` command for the gateway, with the environment the caller chose.

The gateway owns how ``gh`` is called: the arguments, the captured text, the
timeout, and that a failing exit code never raises. Which token ``gh`` carries
is chosen above it, by the app's credentials module, so the gateway imports
nothing from it and the two form no cycle (issue #1659).
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from dev_org.gateway.github.client import GitHubClient

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path


def installation_token(app_id: int, private_key_path: Path, repo: str) -> str:
    """The GitHub App's installation token for ``repo``, minted by the narrow client.

    Only the client is needed, never the whole adapter, so every caller of this
    small runner stays clear of the board and pull request code (issue #5373).
    """
    return GitHubClient(app_id=app_id, private_key_path=private_key_path, repo=repo).installation_token()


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
