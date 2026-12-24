"""Build the board and pull request adapters the reading commands use (issue #3685, epic #3322).

This is a composition root in the service layer, beside ``scenario_wiring``
and ``workspace_wiring``. The approve, evidence split, iteration report and
show commands take their board from here and hand it to the core's board
front, so neither those commands nor the service choose an adapter
(ADR-DEV-012).
"""

from __future__ import annotations

import functools
import os
import shutil
from typing import TYPE_CHECKING

from dev_org import gh_auth, settings
from dev_org.gateway.board_read import expert_reads as _expert_reads
from dev_org.gateway.board_read import reads as _board_reads
from dev_org.gateway.github import GitHubAdapter
from dev_org.gateway.github_dir import GitHubDirAdapter
from dev_org.gateway.local import LocalBoardAdapter

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = [
    "branch_issue_number",
    "closed_dependency_states",
    "ensure_loop_labels",
    "expert_lines_reader",
    "fetch_local_issues",
    "fetch_open_issues",
    "gh",
    "open_prs",
    "show_board",
    "show_pull_requests",
]

#: The loop's board reads (issue #1867), each handed the app-token ``gh``
#: runner the gateway may not import (issue #3850). The work and start
#: commands read the board through these, and the service keeps its old names
#: only as aliases of them, so it imports no board-read adapter itself.
gh = _board_reads.gh
ensure_loop_labels = functools.partial(_board_reads.ensure_loop_labels, run=gh_auth.run_gh)
fetch_open_issues = functools.partial(_board_reads.fetch_open_issues, run=gh_auth.run_gh)
open_prs = functools.partial(_board_reads.open_prs, run=gh_auth.run_gh)
closed_dependency_states = functools.partial(_board_reads.closed_dependency_states, run=gh_auth.run_gh)
fetch_local_issues = _board_reads.fetch_local_issues
branch_issue_number = _board_reads.branch_issue_number


def expert_lines_reader() -> Callable[[str, str], dict[str, int]]:
    """The expert line reader ``dev-org ready-check`` hands the board door (issue #3531)."""
    return lambda repo, body: _expert_reads.expert_lines(
        shutil.which("gh") or "gh", repo, body, run=gh_auth.run_gh
    )


def show_board(repo: str) -> LocalBoardAdapter | GitHubAdapter | None:
    """The board a reading command hands the core's board front (issue #3509).

    ``local:<dir>`` is the file-backed board; any other repository is GitHub,
    read as the App, and None when no App credentials are set up here.
    """
    if repo.startswith("local:"):
        return LocalBoardAdapter(board=_board_reads.local_board(repo.removeprefix("local:")))
    app_id = settings.read_key("GITHUB_APP_ID")
    if not app_id or not settings.PEM_FILE.exists():
        return None
    return GitHubAdapter(app_id=int(app_id), private_key_path=settings.PEM_FILE, repo=repo)


def show_pull_requests() -> GitHubDirAdapter | None:
    """The pull requests ``dev-org show`` reads: the GitHub folder seam when one is set, else none."""
    directory = os.environ.get("DEVORG_GITHUB_DIR") or None
    return GitHubDirAdapter(directory) if directory else None
