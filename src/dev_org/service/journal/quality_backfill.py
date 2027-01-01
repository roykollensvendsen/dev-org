"""Rebuild the quality history from past commits on main (issue #1720).

The history starts on the day ``dev-org quality --record`` first ran. Every
earlier commit on main is still in git, so :func:`backfill` measures the last
commit of each of the last N days again, oldest first, in a throwaway working
copy of its own, and adds each record to the history marked ``backfilled``. A
day the history already has is skipped, so a stopped run can be started again.
One measurement runs at a time: each holds the same lock file the background
refresh after a merge holds (issue #1791).
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import shutil
import subprocess
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core.generation.build.runner import _git as runner_git
from dev_org.core.observe.quality.quality import history as quality_history
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

#: The refs tried, in order, for main's history.
MAIN_REFS = ("origin/main", "main")


def _main_ref(repo: Path) -> str:
    for ref in MAIN_REFS:
        try:
            runner_git(repo, "rev-parse", "--verify", "--quiet", ref)
        except subprocess.CalledProcessError:
            continue
        return ref
    return "HEAD"


def last_commit_per_day(repo: Path, days: int, now: datetime) -> list[tuple[str, str]]:
    """``(commit, committed_at)`` of main's last commit each of the last ``days`` days, today included."""
    first_day = (now.astimezone(UTC) - timedelta(days=days - 1)).date()
    since = datetime.combine(first_day, datetime.min.time(), UTC).isoformat(timespec="seconds")
    out = runner_git(repo, "log", "--first-parent", f"--since={since}", "--format=%H %cI", _main_ref(repo))
    by_day: dict[str, tuple[str, str]] = {}
    for line in reversed(out.splitlines()):
        sha, _, stamp = line.partition(" ")
        when = datetime.fromisoformat(stamp).astimezone(UTC)
        by_day[when.date().isoformat()] = (sha, when.isoformat(timespec="seconds"))
    return [by_day[day] for day in sorted(by_day)]


def _days_in(records: list[dict[str, Any]]) -> set[str]:
    return {str(r.get("measured_at", ""))[:10] for r in records}


@contextlib.contextmanager
def _locked() -> Iterator[None]:
    lock_path = forms.quality_lock_file()
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # wait for a running refresh, never measure beside it
        yield


def measure_in_throwaway(repo: Path, sha: str, measure: Callable[[Path], dict[str, Any]]) -> dict[str, Any]:
    """Check ``sha`` out in a temporary working copy of ``repo``, measure it there, then remove it."""
    parent = Path(tempfile.mkdtemp(prefix="dev-org-backfill-"))
    target = parent / "checkout"
    runner_git(repo, "worktree", "add", "--quiet", "--force", "--detach", str(target), sha)
    try:
        with _locked():
            return measure(target)
    finally:
        runner_git(repo, "worktree", "remove", "--force", str(target))
        shutil.rmtree(parent, ignore_errors=True)


def _rediffed(
    nxt: dict[str, Any], before_now: list[dict[str, Any]], before_then: list[dict[str, Any]]
) -> dict[str, Any]:
    """``nxt`` with its changed modules taken against ``before_now``, so it still fills as it measured."""
    measured = quality_history.filled_modules([*before_then, nxt])
    known = quality_history.filled_modules(before_now)
    return {**nxt, "modules": {name: row for name, row in measured.items() if known.get(name) != row}}


def insert(path: Path, doc: dict[str, Any], rebuilt_at: str) -> None:
    """Put ``doc``'s record into the history at its own date, marked backfilled."""
    records = quality_history.read(path)
    earlier = [r for r in records if r["measured_at"] < doc["measured_at"]]
    later = [r for r in records if r["measured_at"] >= doc["measured_at"]]
    rec = {**quality_history.record(doc, earlier), "backfilled": True, "rebuilt_at": rebuilt_at}
    if later:
        later = [_rediffed(later[0], [*earlier, rec], earlier), *later[1:]]
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(r, sort_keys=True) + "\n" for r in [*earlier, rec, *later])
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def backfill(
    repo: Path,
    days: int,
    history: Path,
    measure: Callable[[Path], dict[str, Any]],
    now: datetime | None = None,
) -> list[str]:
    """Measure the last main commit of each missing day, oldest first; the commits added."""
    now = now or datetime.now(UTC)
    added: list[str] = []
    for sha, committed_at in last_commit_per_day(repo, days, now):
        records = quality_history.read(history)
        if committed_at[:10] in _days_in(records) or any(r.get("commit") == sha for r in records):
            continue
        doc = {**measure_in_throwaway(repo, sha, measure), "commit": sha, "measured_at": committed_at}
        insert(history, doc, datetime.now(UTC).isoformat(timespec="seconds"))
        added.append(sha)
    return added
