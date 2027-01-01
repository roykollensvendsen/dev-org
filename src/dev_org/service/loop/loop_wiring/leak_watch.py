"""Read the leak count of the CI runs on main once a day, keep it, and file its lesson (issue #5244).

The merge pass hands its GitHub adapter here on every pass. On a day whose
count is already kept nothing is run; otherwise ``scripts/leak_count.py
--json`` runs under a time limit, and its document is kept at
``forms.leak_count_path()`` for ``dev-org health``. A script that fails, times
out or prints no document is kept as ``unknown``, never as ``not_due``
(DEL-R51, BOX-R6). A ``due`` verdict files one ``prio:1`` lesson, or comments
on the open one, through :func:`flow_lesson.file_lesson`.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.merge.main_watch import leak_lesson
from dev_org.core.observe.watch.stall.lesson import FAILURES, LABEL
from dev_org.foundation.state import forms
from dev_org.service.hosts import gh_app_run
from dev_org.service.loop.loop_wiring import backlog_backup
from dev_org.service.loop.loop_wiring.flow_lesson import file_lesson

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.adapters.gateway.github import GitHubAdapter
    from dev_org.core.observe.watch.stall.lesson import LessonBoard

#: The script that counts the leaks; it sits in the checkout the loop runs from.
SCRIPT = Path(__file__).resolve().parents[5] / "scripts" / "leak_count.py"

#: How long the count may take: it downloads one artifact per run.
TIMEOUT_SECONDS = 600

#: The rule the lesson's trace records name.
RULE = "test-leak"


def _today() -> date:
    return datetime.now(UTC).date()


def measure(repo: str, script: Path = SCRIPT, timeout: float = TIMEOUT_SECONDS) -> dict[str, object]:
    """The leak-count document, or an unknown one that says why it could not be had."""
    command = [sys.executable, str(script), "--json"]
    try:
        # The script calls gh, so it runs as the loop's app; the runner never raises on exit.
        done = gh_app_run.run_gh(command, repo=repo, timeout=timeout)
    except subprocess.TimeoutExpired:
        return leak_lesson.unknown_document(f"no count within {int(timeout)}s")
    except OSError as error:
        return leak_lesson.unknown_document(f"could not run: {error}")
    if done.returncode != 0:
        return leak_lesson.unknown_document((done.stderr.strip() or f"exit {done.returncode}")[:200])
    try:
        document = json.loads(done.stdout)
    except ValueError:
        return leak_lesson.unknown_document("the count printed no document")
    return document if isinstance(document, dict) else leak_lesson.unknown_document("not a document")


def _keep(document: dict[str, object], path: Path) -> None:
    """Write the document where health reads it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")


def _open_issues(board: LessonBoard) -> list[tuple[str, str]]:
    """The open ``prio:1`` issues as ``(number, title)``."""
    issues = board.open_issues_labelled(LABEL)
    return [(str(issue.get("number")), str(issue.get("title") or "")) for issue in issues]


def watch_daily(
    board: LessonBoard,
    on_event: Callable[[str, dict[str, object]], None],
    *,
    today: Callable[[], date] = _today,
    count: Callable[[], dict[str, object]],
    path: Path | None = None,
) -> str:
    """Count once a day, keep the document, and file or comment its lesson; the issue number or empty."""
    kept_at = path or forms.leak_count_path()
    day = today().isoformat()
    kept = leak_lesson.read_kept(kept_at)
    if kept is not None and kept.get("measured_on") == day:
        return ""
    document = {**count(), "measured_on": day}
    _keep(document, kept_at)
    on_event("leak.counted", {"sandbox": leak_lesson.verdict(document), "leaks": document.get("leaks")})
    if leak_lesson.verdict(document) != leak_lesson.DUE:
        return ""
    try:
        decision = leak_lesson.decide(document, _open_issues(board))
    except FAILURES as error:
        on_event("flow.lesson_failed", {"rule": RULE, "error": str(error)[:300]})
        return ""
    return file_lesson(decision or {}, lambda: board, on_event, rule=RULE)


#: Held while a count runs, so the merge pass never starts a second one.
_RUNNING = threading.Lock()


def _watch_once(board: LessonBoard, repo: str, on_event: Callable[[str, dict[str, object]], None]) -> None:
    """One watch in its thread; the lock is let go when it ends."""
    try:
        watch_daily(board, on_event, count=lambda: measure(repo))
    finally:
        _RUNNING.release()


def in_background(board: LessonBoard, repo: str, on_event: Callable[[str, dict[str, object]], None]) -> bool:
    """Start the daily watch in its own thread, so its downloads never hold up a merge; True if started."""
    kept = leak_lesson.read_kept(forms.leak_count_path())
    if kept is not None and kept.get("measured_on") == _today().isoformat():
        return False
    if not _RUNNING.acquire(blocking=False):
        return False
    threading.Thread(target=_watch_once, args=(board, repo, on_event), name="leak-watch", daemon=True).start()
    return True


def daily_upkeep(board: GitHubAdapter, on_event: Callable[[str, dict[str, object]], None]) -> None:
    """The merge pass's daily upkeep: the backlog backup, then the leak watch (issue #5244)."""
    backlog_backup.take_daily_backup(board, on_event)
    in_background(board, board.repo, on_event)


__all__ = [
    "RULE",
    "SCRIPT",
    "TIMEOUT_SECONDS",
    "daily_upkeep",
    "in_background",
    "measure",
    "watch_daily",
]
