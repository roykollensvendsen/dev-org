"""Build the board and pull request adapters the reading commands use (issue #3685, epic #3322).

This is a composition root in the service layer, beside ``scenario_wiring``
and ``workspace_wiring``. The approve, evidence split, iteration report and
show commands take their board from here and hand it to the core's board
front, so neither those commands nor the service choose an adapter
(ADR-DEV-012).
"""

from __future__ import annotations

import os

from dev_org import settings
from dev_org.gateway.board_read import reads as _board_reads
from dev_org.gateway.github import GitHubAdapter
from dev_org.gateway.github_dir import GitHubDirAdapter
from dev_org.gateway.local import LocalBoardAdapter

__all__ = ["show_board", "show_pull_requests"]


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
