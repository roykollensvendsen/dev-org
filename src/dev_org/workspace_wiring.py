"""The housekeeping helpers with the hub and engine pieces they need handed in.

``dev_org.core.workspace`` uses only the state layer and small core modules, so
the caller hands it the GitHub pull request lookup and the engine owner mark.
These two functions do that once, for the service and the audit command.
It also chooses the board folder and the clock the audit and stop commands
use, so those commands know only the core's contracts and import no gateway
module (issue #3530).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import TYPE_CHECKING

from dev_org import gh_app_run, hub_repo
from dev_org.core import workspace
from dev_org.core.adapter_contracts.engine import OWNER_ENV
from dev_org.core.board_states import BoardWriteError
from dev_org.gateway.board_dir import BOARD_DIR_ENV, BoardDirAdapter, BoardDirError
from dev_org.gateway.clock import Clock

if TYPE_CHECKING:
    from dev_org.core.adapter_contracts.board import BoardAdapter

__all__ = [
    "BOARD_DIR_ENV",
    "board_folder",
    "branch_has_pr",
    "clock",
    "engine_processes",
    "folder_cards",
    "open_pr_heads",
]


def board_folder(directory: str) -> BoardAdapter:
    """The board kept as files in ``directory``, seen only through the core's board contract."""
    return BoardDirAdapter(directory)


def clock() -> Clock:
    """The machine's clock."""
    return Clock()


class _FolderCards:
    """The board folder's card writes, with its error told as the core's ``BoardWriteError``."""

    def __init__(self, board: BoardDirAdapter) -> None:
        self._board = board

    def write_card(self, number: int, column: str, now: str) -> None:
        """Move an issue's card on the board folder."""
        try:
            self._board.write_card(number, column, now)
        except BoardDirError as error:
            raise BoardWriteError(str(error)) from error


def folder_cards(at: Clock) -> _FolderCards | None:
    """The board folder's cards when ``DEVORG_BOARD_DIR`` names one, else None."""
    board_dir = os.environ.get(BOARD_DIR_ENV, "").strip()
    return _FolderCards(BoardDirAdapter(board_dir, at)) if board_dir else None


#: How long, in seconds, the read of a branch's open pull requests may take (DEL-R51).
READ_TIMEOUT = 30


def open_pr_heads(branch: str) -> str | None:
    """The open pull requests on the hub whose head is ``branch``, as JSON.

    None without gh, or when the read runs past ``READ_TIMEOUT`` seconds
    (issue #5135); either way the branch is kept.
    """
    gh = shutil.which("gh")
    if gh is None:
        return None
    repo = hub_repo.hub_repository()
    try:
        return gh_app_run.run_gh(
            [gh, "pr", "list", "-R", repo, "--head", branch, "--json", "number"],
            repo=repo,
            timeout=READ_TIMEOUT,
        ).stdout
    except subprocess.TimeoutExpired:
        return None


def branch_has_pr(branch: str) -> bool:
    """Whether a delivery branch has an open PR on the hub; True when gh is unavailable."""
    return workspace.branch_has_pr(branch, open_pr_heads)


def engine_processes() -> list[tuple[str, str]]:
    """Every engine process this program started, read by the adapter's owner mark."""
    return workspace.engine_processes(OWNER_ENV)
