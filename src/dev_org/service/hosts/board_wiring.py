"""Build the board and pull request adapters the reading commands use (issue #3685, epic #3322).

This is a composition root in the service layer, beside ``scenario_wiring``
and ``workspace_wiring``. The approve, evidence split, iteration report and
show commands take their board from here and hand it to the core's board
front, so neither those commands nor the service choose an adapter
(ADR-DEV-012).

It imports only the settings, the hosts and the adapters, while the loop and
the delivery import it, so the folder plan places it in the hosts domain,
beside ``gh_app_run`` and ``workspace_wiring`` (ADR-DEV-047, issue #6439).
"""

from __future__ import annotations

import functools
import os
import pathlib
import shutil
import subprocess
from typing import TYPE_CHECKING

from dev_org.adapters.gateway import dependency_reads as _dependency_reads
from dev_org.adapters.gateway.board_read import expert_reads as _expert_reads
from dev_org.adapters.gateway.board_read import kept_copy as _kept_copy
from dev_org.adapters.gateway.board_read import reads as _board_reads
from dev_org.adapters.gateway.clock import Clock
from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.adapters.gateway.github_dir import GitHubDirAdapter
from dev_org.adapters.gateway.local import LocalBoardAdapter
from dev_org.adapters.gateway.service import GatewayService, OperationJournal
from dev_org.foundation.state import PostgresOperationJournal
from dev_org.foundation.support import git_run
from dev_org.service import settings
from dev_org.service.hosts import gh_app_run
from dev_org.service.hosts.hub_store import open_hub_store

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Set as AbstractSet
    from datetime import datetime

    #: Of the given issue numbers, those closed as completed.
    Delivered = Callable[[frozenset[int]], frozenset[int]]

__all__ = [
    "GatewayService",
    "GitHubAdapter",
    "OpenNumbers",
    "OperationJournal",
    "board_read_at",
    "branch_issue_number",
    "closed_dependency_states",
    "closed_states_reader",
    "delivery_board",
    "delivery_gateway",
    "ensure_loop_labels",
    "entry_clock",
    "expert_lines_reader",
    "fetch_local_issues",
    "fetch_open_issues",
    "gh",
    "install_hooks",
    "memory_journal",
    "new_board_cycle",
    "open_prs",
    "ready_author_reader",
    "show_board",
    "show_pull_requests",
]

#: The loop's board reads (issue #1867), each handed the app-token ``gh``
#: runner the gateway may not import (issue #3850). The work and start
#: commands read the board through these, and the service keeps its old names
#: only as aliases of them, so it imports no board-read adapter itself.
gh = _board_reads.gh
ensure_loop_labels = functools.partial(_board_reads.ensure_loop_labels, run=gh_app_run.run_gh)
fetch_open_issues = functools.partial(_board_reads.fetch_open_issues, run=gh_app_run.run_gh)
open_prs = functools.partial(_board_reads.open_prs, run=gh_app_run.run_gh)
closed_dependency_states = functools.partial(_board_reads.closed_dependency_states, run=gh_app_run.run_gh)
OpenNumbers = _board_reads.OpenNumbers
#: Begins a loop cycle, whose board reads then share one live read (issue #6873).
new_board_cycle = _board_reads.new_board_cycle
fetch_local_issues = _board_reads.fetch_local_issues
branch_issue_number = _board_reads.branch_issue_number
#: When the board's last good read was kept; ``status`` names a stale board by it (CLI-R17).
board_read_at = _kept_copy.written_at


def expert_lines_reader() -> Callable[[str, str], dict[str, int]]:
    """The expert line reader ``dev-org ready-check`` hands the board door (issue #3531)."""
    return lambda repo, body: _expert_reads.expert_lines(
        shutil.which("gh") or "gh", repo, body, run=gh_app_run.run_gh
    )


def closed_states_reader() -> Callable[[str, AbstractSet[str]], dict[str, str]]:
    """The dependency-state reader ``dev-org ready-check`` hands the board door (issues #3531, #3920)."""
    return lambda repo, numbers: _dependency_reads.closed_dependency_states(
        shutil.which("gh") or "gh", repo, numbers, run=gh_app_run.run_gh
    )


def ready_author_reader(repo: str) -> Callable[[str], str | None]:
    """Who last added ``ready`` to an issue, asked by the delivery right before its engine (issue #6594)."""
    return lambda external_id: _board_reads.ready_author(
        shutil.which("gh") or "gh", repo, external_id, run=gh_app_run.run_gh
    )


def install_hooks() -> None:
    """Point the checkout's ``core.hooksPath`` at the repository's own hooks.

    This is how ``dev-org check`` installs the ``pre-commit`` hook that
    refuses a commit in the main checkout (t-GH-260). A hooks path a user
    already chose is respected; an unset one is set to ``.githooks``, which
    is idempotent. Without git, or outside a repository, nothing changes.
    """
    here = pathlib.Path.cwd()
    try:
        code, _ = git_run.run_git(here, ["config", "--get", "core.hooksPath"])
        if code != 0:  # no hooks path chosen yet; a chosen one is respected
            git_run.run_git(here, ["config", "core.hooksPath", ".githooks"])
    except OSError, RuntimeError, subprocess.TimeoutExpired:
        return  # git is not available on this machine; nothing to configure


def delivery_board(repo: str) -> GitHubAdapter:
    """The GitHub board and git side one delivery runs against, read as the App (issue #3920).

    The adapter class is looked up here at call time, so a test replaces
    ``board_wiring.GitHubAdapter`` rather than reaching into the service.
    """
    app_id = settings.read_key("GITHUB_APP_ID") or "0"
    return GitHubAdapter(app_id=int(app_id), private_key_path=settings.PEM_FILE, repo=repo)


#: The gateway a delivery's runner and the merge commands act through (issue #3920).
delivery_gateway = GatewayService


def memory_journal() -> OperationJournal:
    """The in-memory operations journal a delivery falls back to without a hub (issues #168, #3920)."""
    return OperationJournal()


def durable_journal() -> object:
    """The hub's durable operations journal, or the in-memory twin without a hub (issues #168, #211)."""
    store = open_hub_store()
    if store is None:
        return memory_journal()
    return PostgresOperationJournal(store=store)


def entry_clock() -> Callable[[], datetime]:
    """The program's one clock (GEN-R44) the entry service reads queue delays against (issue #3920)."""
    return Clock().now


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


def delivered_reader(repo: str) -> Delivered:
    """Of the given issue numbers, those closed as completed; a failed read names none (issue #4269)."""
    read = closed_states_reader()

    def delivered(numbers: frozenset[int]) -> frozenset[int]:
        states = read(repo, {str(number) for number in numbers})
        return frozenset(int(number) for number, state in states.items() if state == "completed")

    return delivered
