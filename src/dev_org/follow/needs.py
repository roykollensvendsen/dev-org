"""The pull requests held for the operator, as rows of the Needs you screen (issue #1419).

The trace only knows what dev-org itself did, so a pull request the operator
holds back with ``needs:human`` never reached the Needs you screen. This module
reads those pull requests from the board and turns each into the screen's row:
project, number, title, why it waits, and how many minutes it has waited.
"""

from __future__ import annotations

import json
import re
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


class Reused:
    """``read`` wrapped so its answer is reused for ``seconds`` before the next read."""

    def __init__(self, read: Callable[[], list[dict[str, object]]], seconds: float = REUSE_SECONDS) -> None:
        """Keep ``read`` and how long one answer lasts."""
        self.read = read
        self.seconds = seconds
        self.at: float | None = None
        self.prs: list[dict[str, object]] = []

    def __call__(self) -> list[dict[str, object]]:
        """The last answer while it is fresh, else a new read."""
        if self.at is None or time.monotonic() - self.at > self.seconds:
            self.prs = self.read()
            self.at = time.monotonic()
        return self.prs

    def forget(self) -> None:
        """Read again at the next call, so a released hold leaves the screen at once."""
        self.at = None


def reused(read: Callable[[], list[dict[str, object]]], seconds: float = REUSE_SECONDS) -> Reused:
    """``read`` wrapped so its answer is reused for ``seconds`` before the next read."""
    return Reused(read, seconds)


def number_of(what: str) -> tuple[str, int] | None:
    """``("pull", N)`` for a ``PR #N`` row, ``("issues", N)`` for a ``#N`` row, else None."""
    found = re.match(r"\s*(PR\s*)?#(\d+)\b", what)
    if not found:
        return None
    return ("pull" if found.group(1) else "issues", int(found.group(2)))


def github_url(what: str, repo: str) -> str | None:
    """The GitHub page of the pull request or issue a Needs you row names (issue #1440)."""
    found = number_of(what)
    if found is None or not repo or repo.startswith("local:"):
        return None
    kind, number = found
    return f"https://github.com/{repo}/{kind}/{number}"


def release_hold(number: int, repo: str | None = None, run: Callable[..., object] | None = None) -> bool:
    """Take ``needs:human`` off pull request ``number`` through the hub's GitHub access.

    ``run`` stands in for the GitHub call in tests. True when GitHub took the change.
    """
    repo = repo or hub_repo.hub_repository()
    gh = shutil.which("gh") or "gh"
    call = run or gh_auth.run_gh
    args = [gh, "pr", "edit", str(number), "-R", repo, "--remove-label", NEEDS_HUMAN_LABEL]
    try:
        done = call(args, repo=repo, timeout=15)
    except OSError, subprocess.SubprocessError:
        return False
    return getattr(done, "returncode", 1) == 0
