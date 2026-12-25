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
from dev_org.core.green_draft import GREEN_DRAFT_UNCHANGED
from dev_org.core.labels import NEEDS_HUMAN_LABEL
from dev_org.core.stall import watch as stall_watch
from dev_org.core.views.idle_need import idle_needs
from dev_org.core.views.needs import open_needs, open_stalls

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: Why a held pull request waits, in the screen's own words.
HELD_WHY = "held for you to try"

#: Each stall watch rule in plain words, as Needs you shows it (issue #1658).
STALL_WHY = {
    stall_watch.GREEN_NOT_ARMED: "stalled: green but not set to merge",
    stall_watch.RED_NOT_HANDED_BACK: "stalled: red and not handed back",
    stall_watch.SKIPPED_AGAIN: "stalled: skipped again for the same reason",
    stall_watch.LANE_ON_CLOSED: "stalled: a lane still runs for a closed issue",
    stall_watch.GREEN_BEHIND_BLOCKER: "stalled: green but waiting behind a blocked PR",
    stall_watch.RED_READY_PR: "stalled: a required check failed",
    stall_watch.CHECKS_UNFINISHED: "stalled: a required check has not finished",
    stall_watch.CONFLICT_LEFT: "stalled: left in conflict with main",
    GREEN_DRAFT_UNCHANGED: "stalled: a green draft nobody has moved on",
}


def stall_rows(stalls: list[dict[str, object]], *, project: str) -> list[tuple[str, str, str, int]]:
    """One Needs you row per open stall: project, subject, its rule in plain words, and its age."""
    rows = []
    for stall in stalls:
        rule = str(stall.get("rule") or "")
        why = STALL_WHY.get(rule, f"stalled: {rule}")
        age = stall.get("age_minutes")
        rows.append((project, str(stall.get("subject") or ""), why, age if isinstance(age, int) else 0))
    return rows


def idle_rows(
    records: list[dict[str, object]], now: datetime, *, held: list[dict[str, object]], project: str
) -> list[tuple[str, str, str, int]]:
    """The open idle spell as one Needs you row, only when its blocker waits on the owner (issue #3831).

    A pull request in ``held`` waits on the owner by its ``needs:human`` label.
    """
    owner = [f"PR #{pr.get('number')}" for pr in held if NEEDS_HUMAN_LABEL in _labels(pr)]
    return [
        (
            project,
            _subject(str(need["item"]), need),
            _why(f"idle: {need['count']} issues wait on it", need),
            int(str(need["age_minutes"])),
        )
        for need in idle_needs(records, now, owner)
    ]


def _subject(blocker: str, need: dict[str, object]) -> str:
    """The blocker's number, followed by its title when the spell names one (issue #3642)."""
    title = need.get("title")
    return f"{blocker} {title}" if title else blocker


def _why(waits: str, need: dict[str, object]) -> str:
    """How many issues wait, after the reason in plain words when the spell names one (issue #3642)."""
    reason = need.get("reason")
    return f"{reason}; {waits}" if reason else waits


def trace_stalls(records: list[dict[str, object]], now: datetime) -> list[dict[str, object]]:
    """The stalls the trace still holds open at ``now`` (issue #1756), in one pass over the records.

    A ``flow.stalled`` record opens a stall for its rule and subject; a later
    ``flow.unstalled`` with the same rule and subject closes it. A second open
    record for a stall already open keeps the first one's time, so the age counts
    from when the stall was first written. The reading itself lives in the core's
    Needs you view, so this screen and ``dev-org needs`` never disagree (issue #2469).
    """
    return open_stalls(records, now)


def trace_needs(
    records: list[dict[str, object]], now: datetime
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """The open stalls and the idle spells that wait on the owner, from one pass (issue #3826)."""
    return open_needs(records, now)


def spell_rows(
    spells: list[dict[str, object]], *, project: str, shown: frozenset[str] = frozenset()
) -> list[tuple[str, str, str, int]]:
    """One Needs you row per idle spell on the owner: project, blocker, how many wait, its age.

    A blocker in ``shown`` already has an idle row (``idle_rows``) and is left out.
    """
    rows = []
    for spell in spells:
        subject = _subject(str(spell.get("blocker") or ""), spell)
        if subject in shown:
            continue
        why = _why(f"lanes idle: {spell.get('count')} issues wait on your decision", spell)
        age = spell.get("age_minutes")
        rows.append((project, subject, why, age if isinstance(age, int) else 0))
    return rows


def merged_stalls(
    from_trace: list[dict[str, object]], remembered: list[dict[str, object]]
) -> list[dict[str, object]]:
    """The trace's open stalls, then each one only the stall watch's own memory still holds."""
    seen = {(stall.get("rule"), stall.get("subject")) for stall in from_trace}
    return [*from_trace, *(s for s in remembered if (s.get("rule"), s.get("subject")) not in seen)]


def read_open_stalls(now: datetime, state_path: Path | None = None) -> list[dict[str, object]]:
    """The open stalls the stall watch remembers at ``now``; a small local file, read each refresh."""
    return stall_watch.open_stalls(now, state_path)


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


def page_url(what: str, repo: str | None = None) -> str | None:
    """The GitHub page of a Needs you row's ``PR #N`` or ``#N``; None for anything else (issue #1440)."""
    head = what.split(" ", 2)
    if head[0] in ("PR", "issue") and len(head) > 1:
        kind, number = ("pull" if head[0] == "PR" else "issues"), head[1]
    else:
        kind, number = "issues", head[0]
    if not number.startswith("#") or not number[1:].isdigit():
        return None
    repo = repo or hub_repo.hub_repository()
    if repo.startswith("local:"):
        return None
    return f"https://github.com/{repo}/{kind}/{number[1:]}"


def held_number(why: str, what: str) -> int | None:
    """The number of a row's pull request held with ``needs:human``, or None (issue #1440)."""
    kind, _, rest = what.partition(" ")
    number = rest.split(" ", 1)[0]
    if why != HELD_WHY or kind != "PR" or not number.startswith("#") or not number[1:].isdigit():
        return None
    return int(number[1:])


def release_hold(
    number: int, repo: str | None = None, run: Callable[..., subprocess.CompletedProcess[str]] | None = None
) -> bool:
    """Take ``needs:human`` off pull request ``number``, so the loop may merge it (issue #1440).

    True when GitHub took the label off; False when it could not be reached or refused.
    """
    repo = repo or hub_repo.hub_repository()
    gh = shutil.which("gh") or "gh"
    command = [gh, "pr", "edit", str(number), "-R", repo, "--remove-label", NEEDS_HUMAN_LABEL]
    try:
        done = (run or gh_auth.run_gh)(command, repo=repo, timeout=20)
    except OSError, subprocess.SubprocessError:
        return False
    return done.returncode == 0


class Reused:
    """A board read whose answer is reused for a while, and can forget one released pull request."""

    def __init__(self, read: Callable[[], list[dict[str, object]]], seconds: float) -> None:
        """Keep ``read``, whose answer is reused for ``seconds``."""
        self.read = read
        self.seconds = seconds
        self.prs: list[dict[str, object]] = []
        self.at: float | None = None

    def __call__(self) -> list[dict[str, object]]:
        """The kept answer, read again once it is older than ``seconds``."""
        if self.at is None or time.monotonic() - self.at > self.seconds:
            self.prs = self.read()
            self.at = time.monotonic()
        return self.prs

    def forget(self, number: int) -> None:
        """Drop pull request ``number`` from the kept answer, so its row leaves at the next draw."""
        self.prs = [pr for pr in self.prs if pr.get("number") != number]


def reused(read: Callable[[], list[dict[str, object]]], seconds: float = REUSE_SECONDS) -> Reused:
    """``read`` wrapped so its answer is reused for ``seconds`` before the next read."""
    return Reused(read, seconds)
