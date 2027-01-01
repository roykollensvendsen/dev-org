"""The merged changes that needed a repair, as ``dev-org stats --json`` prints them (issue #4480).

GitHub says which pull requests merged and what they say; this checkout's
history of main says which lines each one wrote. The rule that calls a change
repaired is :mod:`dev_org.core.observe.flow.flow.repairs`. When a source cannot be read, or
a day of merges is missing from GitHub's answer, no day is printed at all: a
count with a hole in it would look like work that held.
"""

from __future__ import annotations

import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.generation.build.runner import _git as runner_git
from dev_org.core.observe.flow.flow import repairs
from dev_org.entries.commands import quality

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    Rows = list[dict[str, object]]
    #: Asks GitHub: the answer's name, the moment it reaches back to, the question, the seconds to keep it.
    Ask = Callable[[str, datetime, list[str], float], Rows]

#: The days shown: a full week that has settled, and the week still open.
DAYS = 14

#: How long GitHub's answer for the running day is kept, and how many days are asked at once.
KEEP_RUNNING_S = 300.0
MOST_AT_ONCE = 8

#: A finished day's merges no longer change, so GitHub's answer is kept until the day leaves the list.
KEEP_FINISHED_S = (DAYS + 1) * 86400.0

NO_HISTORY = "the history of main could not be read from this folder"

_INTENT = re.compile(r"^## Intent$(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)
_DELIVERS = re.compile(r"^\W*(?:Closes|Fixes|Resolves|Part of) #(\d+)", re.MULTILINE | re.IGNORECASE)
_COMMIT = "\x01"


@dataclass
class Commit:
    """One commit on main and the lines it wrote and removed, each with its file."""

    sha: str
    day: str
    added: set[repairs.Line] = field(default_factory=set)
    removed: set[repairs.Line] = field(default_factory=set)


@dataclass
class _DiffReader:
    """Reads ``git log -p -U0`` line by line."""

    commits: list[Commit] = field(default_factory=list)
    path: str = ""
    in_header: bool = True

    def take(self, line: str) -> None:
        if line.startswith(_COMMIT):
            sha, _, stamp = line[1:].partition(" ")
            self.commits.append(Commit(sha, _utc_day(datetime.fromisoformat(stamp))))
        elif line.startswith("diff --git "):
            self.in_header = True
        elif line.startswith("@@"):
            self.in_header = False
        elif self.in_header:
            self._header(line)
        else:
            self._content(line)

    def _header(self, line: str) -> None:
        """Remember the file: its new name, or its old one when the commit deletes it."""
        if line.startswith(("--- a/", "+++ b/")):
            self.path = line[6:].rstrip("\t")

    def _content(self, line: str) -> None:
        commit = self.commits[-1]
        if line.startswith("+"):
            commit.added.add((self.path, line[1:]))
        elif line.startswith("-"):
            commit.removed.add((self.path, line[1:]))


def _utc_day(moment: datetime) -> str:
    return moment.astimezone(UTC).date().isoformat()


def commits_in(log: str) -> list[Commit]:
    """The commits of a ``git log`` printed by :func:`main_commits`, in its order."""
    reader = _DiffReader()
    for line in log.split("\n"):
        reader.take(line)
    return reader.commits


def main_commits(checkout: Path, since: datetime) -> list[Commit]:
    """Main's commits since ``since``, oldest first; empty when the history cannot be read."""
    try:
        ref = quality.changes_from(checkout)["ref"]
        log = runner_git(
            checkout,
            "log",
            "--first-parent",
            "--reverse",
            f"--since={since.isoformat()}",
            "--patch",
            "--unified=0",
            "--no-color",
            "--no-ext-diff",
            "--src-prefix=a/",
            "--dst-prefix=b/",
            f"--format={_COMMIT}%H %cI",
            ref,
        )
    except OSError, ValueError, subprocess.CalledProcessError:
        return []
    return commits_in(log)


def pull_request_args(day: str) -> list[str]:
    """The pull requests merged on one day (UTC), with what they say and the commit they ended in."""
    fields = "number,title,body,mergedAt,mergeCommit"
    return [
        "pr",
        "list",
        "--state",
        "merged",
        "--search",
        f"merged:{day}",
        "--limit",
        "1000",
        "--json",
        fields,
    ]


def _says(body: str) -> str:
    """The pull request's own account of why; the rest quotes the issue and dev-org's records."""
    intent = _INTENT.search(body)
    return intent[1] if intent else body


def change_of(row: dict[str, object]) -> repairs.Change:
    """One of GitHub's merged pull requests as the rule reads it, without its lines."""
    body = str(row.get("body") or "").replace("\r\n", "\n")
    merge = row.get("mergeCommit")
    sha = str(merge.get("oid") or "") if isinstance(merge, dict) else ""
    return repairs.Change(
        number=int(str(row["number"])),
        title=str(row.get("title") or ""),
        merged_at=datetime.fromisoformat(str(row["mergedAt"])),
        says=_says(body),
        issues=frozenset(int(number) for number in _DELIVERS.findall(body)),
        commits=(sha,) if sha else (),
    )


def _with_lines(change: repairs.Change, commits: list[Commit]) -> repairs.Change:
    return replace(
        change,
        commits=tuple(commit.sha for commit in commits),
        added=frozenset[repairs.Line]().union(*(commit.added for commit in commits)),
        removed=frozenset[repairs.Line]().union(*(commit.removed for commit in commits)),
    )


def with_lines(changes: Iterable[repairs.Change], commits: Iterable[Commit]) -> list[repairs.Change]:
    """Each change with the lines of its commits.

    A pull request lands as one or more commits in a row, and GitHub names
    the last, so the commits up to it since the one before are its own.
    """
    ends = {sha: change for change in changes for sha in change.commits}
    found = {change.number: change for change in ends.values()}
    own: list[Commit] = []
    for commit in commits:
        own.append(commit)
        if change := ends.get(commit.sha):
            found[change.number] = _with_lines(change, own)
            own = []
    return list(found.values())


def merged_changes(days: list[str], ask: Ask) -> list[repairs.Change]:
    """The pull requests merged on ``days``, the last of them today, every day asked at once."""

    def merged_on(day: str) -> Rows:
        # A day kept while it was still running is not whole, so it has a name of its own.
        running = day == days[-1]
        name, keep_s = (
            (f"merged-{day}-so-far", KEEP_RUNNING_S) if running else (f"merged-{day}", KEEP_FINISHED_S)
        )
        return ask(name, datetime.fromisoformat(f"{day}T00:00:00+00:00"), pull_request_args(day), keep_s)

    with ThreadPoolExecutor(max_workers=MOST_AT_ONCE) as pool:
        answers = list(pool.map(merged_on, days))
    return [change_of(row) for rows in answers for row in rows]


def _hole(changes: list[repairs.Change], commits: list[Commit]) -> str | None:
    """Why the days cannot be counted, or nothing when both sources answered for every day."""
    if not commits:
        return NO_HISTORY
    missing = {commit.day for commit in commits} - {_utc_day(change.merged_at) for change in changes}
    return f"GitHub named no merged pull request for {', '.join(sorted(missing))}" if missing else None


def document(changes: list[repairs.Change], commits: list[Commit], now: datetime) -> dict[str, object]:
    """The ``repairs`` part of the stats document: one row per day, or why there is none."""
    unread = _hole(changes, commits)
    verdicts = [] if unread else repairs.judge(with_lines(changes, commits), now)
    return {"unread": unread, "days": repairs.per_day(verdicts, now)}


def read(now: datetime, ask: Ask) -> dict[str, object]:
    """The last 14 days' merged changes and how many were repaired; ``ask`` answers for GitHub."""
    today = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    since = today - timedelta(days=DAYS - 1)
    days = [_utc_day(since + timedelta(days=i)) for i in range(DAYS)]
    return document(merged_changes(days, ask), main_commits(Path.cwd(), since), now)
