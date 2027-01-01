"""What ``dev-org stats`` asks GitHub: pull requests and CI runs of a span (issue #2431).

Each list asks only for the span the window needs, and the two are asked at
the same time. The last answer of each is kept on disk for five minutes, so
switching windows in the Stats tab, which starts a new ``dev-org stats`` each
time, does not ask GitHub again.
"""

from __future__ import annotations

import contextlib
import json
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

from dev_org.foundation.state import forms
from dev_org.foundation.support import hub_repo
from dev_org.service.hosts import gh_app_run

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime
    from pathlib import Path

KEEP_S = 300.0
#: No answer is of use longer than this; older ones are removed.
LONGEST_KEPT_S = 15 * 86400.0
# The CI-run list pages slowly, about 20 seconds per thousand runs, so it is
# asked in slices of half a day that run side by side.
SLICE = timedelta(hours=12)
MOST_AT_ONCE = 8
Rows = list[dict[str, object]]


def _gh_list(args: list[str]) -> Rows:
    """What a ``gh ... list --json`` prints for the hub's repository; empty when ``gh`` cannot answer."""
    repo = hub_repo.hub_repository()
    gh = shutil.which("gh")
    if gh is None:
        return []
    try:
        done = gh_app_run.run_gh([gh, *args, "-R", repo], repo=repo, timeout=60)
        got = json.loads(done.stdout) if done.returncode == 0 else []
    except OSError, ValueError, subprocess.SubprocessError:
        return []
    return got if isinstance(got, list) else []


def _stamp(since: datetime) -> str:
    return since.strftime("%Y-%m-%dT%H:%M:%SZ")


def pull_request_args(since: datetime) -> list[str]:
    """The pull requests touched since ``since``, with their merge times and branches."""
    return [
        "pr",
        "list",
        "--state",
        "all",
        "--search",
        f"updated:>={_stamp(since)}",
        "--limit",
        "1000",
        "--json",
        "number,createdAt,mergedAt,closedAt,headRefName",
    ]


def ci_run_args(since: datetime, until: datetime | None = None) -> list[str]:
    """The runs of the ``checks`` workflow started from ``since`` up to ``until`` (issue #1456).

    Only that workflow: the short ``secrets`` and ``issue-check`` runs would
    pull the median CI time towards zero.
    """
    created = f"{_stamp(since)}..{_stamp(until)}" if until else f">={_stamp(since)}"
    return [
        "run",
        "list",
        "--workflow",
        forms.CHECKS_WORKFLOW,
        "--created",
        created,
        "--limit",
        "1000",
        "--json",
        "workflowName,headBranch,status,conclusion,createdAt,startedAt,updatedAt",
    ]


def run_slices(since: datetime, now: datetime) -> list[list[str]]:
    """The CI runs since ``since`` asked as slices of ``SLICE``, so the slow paging runs side by side."""
    starts = [since]
    while starts[-1] + SLICE < now:
        starts.append(starts[-1] + SLICE)
    ends: list[datetime | None] = [*starts[1:], None]
    return [ci_run_args(a, b) for a, b in zip(starts, ends, strict=True)]


@dataclass(frozen=True)
class Kept:
    """GitHub's answers kept in ``folder`` for ``keep_s`` seconds, read with ``clock`` and ``ask``."""

    folder: Path
    keep_s: float = KEEP_S
    clock: Callable[[], float] = time.time
    ask: Callable[[list[str]], Rows] = _gh_list

    def kept(self, name: str, since: datetime) -> Rows | None:
        """The kept answer for ``name`` when it is fresh and reaches back to ``since``, else nothing."""
        try:
            kept = json.loads((self.folder / f"{name}.json").read_text())
            fresh = self.clock() - float(kept["asked_at"]) < self.keep_s
            covers = str(kept["since"]) <= _stamp(since)
            rows = kept["rows"]
        except OSError, ValueError, KeyError, TypeError:
            return None
        return rows if fresh and covers and isinstance(rows, list) else None

    def keep(self, name: str, since: datetime, asked_at: float, rows: Rows) -> None:
        """Keep GitHub's answer for ``name``; an empty answer is not kept, so a failed ask is retried."""
        if not rows:
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            body = {"asked_at": asked_at, "since": _stamp(since), "rows": rows}
            (self.folder / f"{name}.json").write_text(json.dumps(body))
        except OSError:
            return


def joined(parts: list[Rows]) -> Rows:
    """The rows of all slices, each once: two slices share the second on their border."""
    seen: dict[str, dict[str, object]] = {}
    for row in (r for part in parts for r in part):
        seen.setdefault(json.dumps(row, sort_keys=True), row)
    return list(seen.values())


def _ask_and_keep(store: Kept, since: datetime, missing: dict[str, list[list[str]]]) -> dict[str, Rows]:
    """GitHub's rows for each missing list, every ask made at the same time and each answer kept."""
    asked_at = store.clock()
    got: dict[str, Rows] = {}
    with ThreadPoolExecutor(max_workers=MOST_AT_ONCE) as pool:
        pending = {name: [pool.submit(store.ask, a) for a in asks] for name, asks in missing.items()}
        for name, futures in pending.items():
            got[name] = joined([f.result() for f in futures])
            store.keep(name, since, asked_at, got[name])
    return got


def _drop_old(folder: Path, now: float) -> None:
    """Remove the answers nobody asks for any more, such as one for a day long past."""
    with contextlib.suppress(OSError):
        for path in folder.glob("*.json"):
            if now - path.stat().st_mtime > LONGEST_KEPT_S:
                path.unlink(missing_ok=True)


def read_kept(name: str, since: datetime, args: list[str], keep_s: float) -> Rows:
    """GitHub's answer to one question, from disk while it is younger than ``keep_s`` seconds."""
    store = Kept(forms.stats_cache_dir(), keep_s=keep_s, ask=_gh_list)
    held = store.kept(name, since)
    if held is not None:
        return held
    _drop_old(store.folder, store.clock())
    return _ask_and_keep(store, since, {name: [args]})[name]


def read_both(since: datetime, now: datetime, kept: Kept | None = None) -> tuple[Rows, Rows]:
    """The pull requests and the CI runs since ``since``, every ask to GitHub made at the same time."""
    store = kept or Kept(forms.stats_cache_dir())
    wanted = {"pull-requests": [pull_request_args(since)], "ci-runs": run_slices(since, now)}
    held = {name: store.kept(name, since) for name in wanted}
    missing = {name: asks for name, asks in wanted.items() if held[name] is None}
    got = _ask_and_keep(store, since, missing)
    prs, runs = (got.get(name) or held[name] or [] for name in ("pull-requests", "ci-runs"))
    return prs, runs
