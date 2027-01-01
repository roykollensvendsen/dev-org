"""Read the open pull requests from GitHub, for the loop at its open pull request limit (issue #4808).

A composition root in the service layer, beside ``board_wiring``: it reads
GitHub through ``gh`` as the app, and the caller hands the rows to the core's
rule of what stands still (ADR-DEV-012).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import stuck_from
from dev_org.service.hosts import gh_app_run

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.board.loop.board_loop.open_pr_limit import StuckPr

Rows = list[dict[str, object]]
_FIELDS = "number,isDraft,body,createdAt,mergeable,statusCheckRollup"


def open_prs(repo: str) -> Rows:
    """The open pull requests as ``gh pr list`` prints them.

    The loop reads them on every look below the limit too (issue #6280), so a
    loop test replaces this one name to keep off the real GitHub (issue #6297).
    """
    gh = shutil.which("gh") or "gh"
    command = [gh, "pr", "list", "--repo", repo, "--state", "open", "--limit", "100", "--json", _FIELDS]
    done = gh_app_run.run_gh(command, repo=repo, timeout=60)
    return list(json.loads(done.stdout or "[]")) if done.returncode == 0 else []


def reader[T](
    repo: str, decide: Callable[[Rows], list[T]], read: Callable[[str], Rows] | None = None
) -> Callable[[], list[T]]:
    """The loop's ``stuck_prs`` seam: a fact that cannot be read means nothing is stuck.

    Without ``read`` it reads :func:`open_prs` at call time, so a patched reader is seen.
    """

    def _stuck() -> list[T]:
        try:
            return decide((read or open_prs)(repo))
        except OSError, ValueError, subprocess.SubprocessError:
            return []

    return _stuck


def stuck_reader(repo: str) -> Callable[[], list[StuckPr]]:
    """The running loop's reader of stuck pull requests on ``repo``, by the core's rule (issue #5088)."""
    return reader(repo, stuck_from)
