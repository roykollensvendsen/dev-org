"""The housekeeping helpers with the hub and engine pieces they need handed in.

``dev_org.core.workspace`` uses only the state layer and small core modules, so
the caller hands it the GitHub pull request lookup and the engine owner mark.
These two functions do that once, for the service and the audit command.
"""

from __future__ import annotations

import shutil

from dev_org import gh_auth, hub_repo
from dev_org.agents.protocol import OWNER_ENV
from dev_org.core import workspace


def open_pr_heads(branch: str) -> str | None:
    """The open pull requests on the hub whose head is ``branch``, as JSON; None without gh."""
    gh = shutil.which("gh")
    if gh is None:
        return None
    repo = hub_repo.hub_repository()
    return gh_auth.run_gh(
        [gh, "pr", "list", "-R", repo, "--head", branch, "--json", "number"], repo=repo
    ).stdout


def branch_has_pr(branch: str) -> bool:
    """Whether a delivery branch has an open PR on the hub; True when gh is unavailable."""
    return workspace.branch_has_pr(branch, open_pr_heads)


def engine_processes() -> list[tuple[str, str]]:
    """Every engine process this program started, read by the adapter's owner mark."""
    return workspace.engine_processes(OWNER_ENV)
