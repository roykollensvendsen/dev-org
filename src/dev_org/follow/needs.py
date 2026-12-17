"""The pull requests held for the operator, as rows of the Needs you screen (issue #1419).

The trace only knows what dev-org itself did, so a pull request the operator
holds back with ``needs:human`` never reached the Needs you screen. This module
reads those pull requests from the board and turns each into the screen's row:
project, number, title, why it waits, and how many minutes it has waited.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from datetime import datetime
from typing import TYPE_CHECKING

from dev_org import gh_auth, hub_repo
from dev_org.core.labels import NEEDS_HUMAN_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable

#: Why a held pull request waits, in the screen's own words.
HELD_WHY = "held for you to try"

#: Seconds one board read is reused, so the view's refresh never waits on GitHub each time.
REUSE_SECONDS = 60.0


def _minutes(when: object, now: datetime) -> int:
    """Whole minutes from a GitHub time to ``now``; 0 for a time that cannot be read."""
    try:
        start = datetime.fromisoformat(str(when or ""))
    except ValueError:
        return 0
    if start.tzinfo is None:
        start = start.replace(tzinfo=now.tzinfo)
    return max(0, int((now - start).total_seconds() // 60))


def _labels(pr: dict[str, object]) -> set[str]:
    raw = pr.get("labels")
    if not isinstance(raw, list):
        return set()
    names = (label.get("name") if isinstance(label, dict) else label for label in raw)
    return {str(name).strip().lower() for name in names if name}


def held_rows(
    prs: list[dict[str, object]], *, now: datetime, project: str
) -> list[tuple[str, str, str, int]]:
    """One Needs you row per open pull request labelled ``needs:human``.

    The row is ``(project, "PR #N title", why, minutes waiting)``, the shape the
    screen already draws. The wait counts from the pull request's opening,
    the only time a plain list read gives.
    """
    rows = []
    for pr in prs:
        number = pr.get("number")
        if not isinstance(number, int) or NEEDS_HUMAN_LABEL not in _labels(pr):
            continue
        title = str(pr.get("title") or "").strip()
        what = f"PR #{number} {title}".rstrip()
        rows.append((project, what, HELD_WHY, _minutes(pr.get("createdAt"), now)))
    return rows


def read_held_prs(repo: str | None = None) -> list[dict[str, object]]:
    """The open pull requests labelled ``needs:human`` on ``repo``; none when GitHub cannot say.

    ``repo`` defaults to the hub's own repository, the one its loop works on.
    """
    repo = repo or hub_repo.hub_repository()
    gh = shutil.which("gh")
    if not gh or repo.startswith("local:"):
        return []
    try:
        probe = gh_auth.run_gh(
            [
                gh,
                "pr",
                "list",
                "-R",
                repo,
                "--state",
                "open",
                "--label",
                NEEDS_HUMAN_LABEL,
                "--json",
                "number,title,labels,createdAt",
            ],
            repo=repo,
            timeout=10,
        )
    except OSError, subprocess.SubprocessError:
        return []
    if probe.returncode != 0:
        return []
    try:
        prs = json.loads(probe.stdout)
    except json.JSONDecodeError:
        return []
    return [pr for pr in prs if isinstance(pr, dict)] if isinstance(prs, list) else []


def reused(
    read: Callable[[], list[dict[str, object]]], seconds: float = REUSE_SECONDS
) -> Callable[[], list[dict[str, object]]]:
    """``read`` wrapped so its answer is reused for ``seconds`` before the next read."""
    kept: dict[str, object] = {}

    def cached() -> list[dict[str, object]]:
        at = kept.get("at")
        if not isinstance(at, float) or time.monotonic() - at > seconds:
            kept["prs"] = read()
            kept["at"] = time.monotonic()
        prs = kept["prs"]
        return prs if isinstance(prs, list) else []

    return cached
