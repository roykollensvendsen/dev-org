"""The ``show`` command: everything about one issue (CLI-R22).

One issue, the read line, then the rows in the page's order: ``state``,
``waits``, ``ready``, ``attempt``, ``used``, ``branch``, ``commits``,
``checks``, ``PR``, ``latest`` and ``you``. A row with no answer yet says so
in words. The board, the durable log and the clock are read through the seams
below, so production and a test read them the same way.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from dev_org import cli_shell, cli_view, service
from dev_org.core import board as board_core

if TYPE_CHECKING:
    import argparse

    from dev_org.core.board import BoardIssue
    from dev_org.state.models import Attempt, Event, Task
    from dev_org.state.store import Store

#: The limit of attempts one delivery gets (DEL-R14).
ATTEMPT_LIMIT = 3

#: The time an attempt gets before it is out of time (the ``of 30m``).
ATTEMPT_BUDGET = timedelta(minutes=30)

#: The width of the row label column, and the one space after it.
_LABEL = 8
_INDENT = _LABEL + 1


def _now() -> datetime:
    """The moment the view is read, in local time."""
    return datetime.now().astimezone()


def _board(repo: str) -> list[BoardIssue]:
    """Every open issue, as the selector sees it."""
    return service._fetch_open_issues(repo)


def _store() -> Store | None:
    """The durable log, read-only, or None when it cannot be reached."""
    try:
        return service._durable_store(read_only=True)
    except Exception:  # noqa: BLE001 - any failure here is one answer: the log is down
        return None


def _issue_number(task_id: str, external_id: str | None) -> str | None:
    """The issue number a stored task stands for, when it stands for one."""
    if external_id and external_id.isdigit():
        return external_id
    if task_id.startswith("t-GH-"):
        number = task_id.removeprefix("t-GH-")
        if number.isdigit():
            return number
    return None


def _task_of(store: Store | None, number: str) -> Task | None:
    """The stored task of one issue, or None when the log does not know it."""
    if store is None:
        return None
    for task in store.all_tasks():
        if _issue_number(task.id, task.external_id) == number:
            return task
    return None


def _attempts_of(store: Store | None, number: str) -> list[Attempt]:
    """Every attempt of one issue's task, oldest first."""
    task = _task_of(store, number)
    if store is None or task is None:
        return []
    return sorted(store.attempts_for_task(task.id), key=lambda attempt: attempt.started_at)


def _events_of(store: Store | None, attempt: Attempt | None) -> list[Event]:
    """Every event of one attempt, oldest first."""
    if store is None or attempt is None:
        return []
    return sorted(store.events_for_attempt(attempt.id), key=lambda event: event.occurred_at)


def _payload(event: Event) -> dict[str, Any]:
    """An event's payload as a mapping, empty when it is not one."""
    return event.payload if isinstance(event.payload, dict) else {}


def _word(event: Event) -> str:
    """The one-word kind of an event, as the log page names it."""
    return event.event_type.rsplit(".", maxsplit=1)[-1]


def _text_of(event: Event) -> str:
    """The text an event carries, in the first key that has one."""
    payload = _payload(event)
    for key in ("message", "summary", "text", "reason", "title"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _field(events: list[Event], key: str) -> object:
    """The newest value one payload key holds across an attempt's events."""
    for event in reversed(events):
        value = _payload(event).get(key)
        if value not in (None, ""):
            return value
    return None


def _last_sign(events: list[Event], attempt: Attempt | None) -> datetime | None:
    """The newest event of an attempt: its last sign of life."""
    if attempt is None:
        return None
    return events[-1].occurred_at if events else attempt.started_at


def _failed_count(attempts: list[Attempt], attempt: Attempt) -> int:
    """How many attempts before this one failed (DEL-R14)."""
    failed = 0
    for earlier in attempts:
        if earlier.id == attempt.id:
            break
        if earlier.status == "failed":
            failed += 1
    return failed


def _state_word(  # noqa: PLR0911 - one return per state is the clearest shape
    issue: BoardIssue, attempt: Attempt | None, events: list[Event], now: datetime
) -> str:
    """Line two of CLI-R10 for one issue, in the state it is in."""
    if attempt is not None and attempt.status == "waiting":
        asked = _field(events, "asked_at")
        age = (
            cli_view.age((now - cli_view.local(asked)).total_seconds()) if isinstance(asked, datetime) else ""
        )
        return f"needs you: asked {age}" if age else "needs you: a question waits"
    if attempt is not None and attempt.status == "interrupted":
        return "needs you: stopped"
    if "partial" in issue.labels or "needs:split" in issue.labels:
        return "partial: must be split"
    if attempt is not None and attempt.status == "running":
        elapsed = cli_view.duration((now - cli_view.local(attempt.started_at)).total_seconds())
        seen = _last_sign(events, attempt)
        quiet = seen is not None and (now - cli_view.local(seen)) >= cli_view.QUIET_AFTER
        seen_text = cli_view.age((now - cli_view.local(seen)).total_seconds()) if seen else "nothing yet"
        word = "quiet" if quiet else "running"
        return f"{word} {elapsed} of {cli_view.limit(ATTEMPT_BUDGET.total_seconds())}, seen {seen_text}"
    if attempt is not None and attempt.status == "failed":
        return "failed"
    if attempt is not None and attempt.status == "completed":
        if issue.has_open_pr:
            return "checking: pull request open"
        when = cli_view.clock(attempt.ended_at) if attempt.ended_at else ""
        return f"done: {when}".rstrip(": ")
    if issue.blocked_by:
        return f"waiting for #{min(issue.blocked_by, key=int)} to merge"
    if board_core.eligible(issue) is None:
        band = f", priority {board_core.priority_of(issue)}"
        return f"ready{band}"
    return "waiting to be marked ready"


def _state_mark(issue: BoardIssue, attempt: Attempt | None) -> str:  # noqa: PLR0911 - one per state
    """The mark of the issue's state, from the shared vocabulary."""
    if attempt is not None and attempt.status in ("waiting", "interrupted"):
        return "question"
    if attempt is not None and attempt.status == "running":
        return "running"
    if attempt is not None and attempt.status == "failed":
        return "failed"
    if attempt is not None and attempt.status == "completed":
        return "checking" if issue.has_open_pr else "done"
    if "partial" in issue.labels or "needs:split" in issue.labels:
        return "partial"
    if board_core.eligible(issue) is None:
        return "ready"
    return "waiting"


def _row(label: str, value: str, width: int) -> list[str]:
    """One row: the label, then the value wrapped under its first character."""
    prefix = f"{label:<{_LABEL}} "
    lines = cli_view.wrap(value, width - _INDENT) or [""]
    return [prefix + lines[0], *[f"{'':<{_INDENT}}{line}" for line in lines[1:]]]


def _waits(issue: BoardIssue, board: list[BoardIssue]) -> list[str]:
    """The ``waits`` row: each open dependency as its own two lines."""
    lines: list[str] = []
    by_number = {peer.external_id: peer for peer in board}
    for number in sorted(issue.blocked_by, key=int):
        peer = by_number.get(number)
        if peer is None:
            lines.append(f"#{number} (not open any more)")
            continue
        mark = cli_view.mark("checking" if peer.has_open_pr else "waiting")
        lines.append(f"{mark} #{peer.external_id} {peer.title}")
        if peer.has_open_pr:
            lines.append("checking: pull request open")
        else:
            lines.append("waiting for its delivery")
    return lines


def _ready(issue: BoardIssue) -> str:
    """The ``ready`` row: how many of the three hold, and what is missing."""
    holds = [
        board_core.READY_LABEL in issue.labels,
        board_core.has_expected_files(issue.body),
        not issue.blocked_by,
    ]
    held = sum(1 for hold in holds if hold)
    parts = []
    if holds[0]:
        parts.append("marked ready")
    if holds[1]:
        parts.append("lists its files")
    if holds[2]:
        parts.append("depends on nothing open")
    missing = []
    if not holds[0]:
        missing.append("not marked ready")
    if not holds[1]:
        missing.append("no list of files")
    if issue.blocked_by:
        missing.append(f"#{min(issue.blocked_by, key=int)} is still open")
    text = f"{held} of 3: {', '.join(parts)}" if parts else "0 of 3"
    if missing:
        text += f"; missing: {', '.join(missing)}"
    return text


def _attempt_row(attempts: list[Attempt], attempt: Attempt, events: list[Event]) -> str:
    """The ``attempt`` row: number, failures, engine, model, node, and the end."""
    number = attempts.index(attempt) + 1
    failed = _failed_count(attempts, attempt)
    engine = _field(events, "engine") or "unknown"
    model = _field(events, "model") or "unknown"
    node = _field(events, "node") or "local"
    text = f"{number}, {failed} of {ATTEMPT_LIMIT} failed: {engine}, {model}, {node}"
    reason = _field(events, "reason")
    if attempt.status == "completed" and isinstance(reason, str):
        text += f"; {reason.replace('_', ' ')}"
    elif attempt.status == "waiting":
        text += "; it stopped to ask"
    elif attempt.status == "interrupted":
        text += "; stopped by you"
    elif attempt.status == "failed":
        text += "; failed"
    return text


def _usage(attempts: list[Attempt], events_of: dict[str, list[Event]]) -> str:
    """The ``used`` row: what the engine reported, summed, never an estimate."""
    ended = [attempt for attempt in attempts if attempt.ended_at is not None]
    if not ended:
        return "not reported yet"
    seconds = tokens = cost = 0.0
    reported = 0
    complete = True
    for attempt in ended:
        usage = _field(events_of[attempt.id], "usage")
        if not isinstance(usage, dict):
            complete = False
            continue
        reported += 1
        seconds += float(usage.get("engine_seconds") or 0)
        tokens += float(usage.get("tokens") or 0)
        cost += float(usage.get("cost_usd") or 0)
    if reported == 0:
        return "unknown"
    parts = [cli_view.duration(seconds), f"{tokens / 1000:.0f}k tokens", f"USD {cost:.2f}"]
    text = ", ".join(parts) + " (claimed)"
    return f"at least {text}" if not complete else text


def _commits(events: list[Event], now: datetime) -> str:
    """The ``commits`` row: count, newest subject, files and time."""
    commits = [event for event in events if _word(event) in ("committed", "commit")]
    if not commits:
        return "none yet"
    newest = commits[-1]
    payload = _payload(newest)
    subject = str(payload.get("subject") or _text_of(newest) or "untitled")
    files = payload.get("files")
    count_files = f"{files} files, " if files else ""
    return f'{len(commits)}: "{subject}", {count_files}{cli_view.moment_short(newest.occurred_at, now=now)}'


def _checks(events: list[Event], now: datetime) -> str:
    """The ``checks`` row: the local result, then the PR once CI ran."""
    local = None
    for event in reversed(events):
        payload = _payload(event)
        if payload.get("checks"):
            local = (payload.get("checks"), event.occurred_at)
            break
    if local is None:
        return "not run yet"
    result, at = local
    return f"local: {result}, {cli_view.moment_short(at, now=now)}"


def _pr(issue: BoardIssue, events: list[Event]) -> str:
    """The ``PR`` row: number, draft or not, and labels."""
    number = _field(events, "pr_number")
    if number is None and not issue.has_open_pr:
        return "none yet"
    labels = sorted(label for label in issue.labels if label != "ready" and not label.startswith("prio:"))
    joined = (
        ", ".join(labels[:-1]) + " and " + labels[-1] if len(labels) > 1 else (labels[0] if labels else "")
    )
    head = f"#{number}" if number is not None else "open"
    draft = "a draft" if _field(events, "pr_draft") else "not a draft"
    return f"{head}, {draft}" + (f", labelled {joined}" if joined else "")


def _latest(events: list[Event]) -> str:
    """The ``latest`` row: time, word and text of the newest event."""
    if not events:
        return "nothing yet"
    event = events[-1]
    text = _text_of(event)
    line = f"{cli_view.clock(event.occurred_at)} {_word(event)}"
    return f"{line} {text}".rstrip()


def _you(issue: BoardIssue, attempt: Attempt | None, events: list[Event]) -> list[str]:
    """The ``you`` row: what is asked, in full, then the command."""
    number = issue.external_id
    if attempt is not None and attempt.status == "waiting":
        question = _field(events, "question") or "a question waits"
        return ["a question waits for you:", f'"{question}"', f'  dev-org answer {number} "<your answer>"']
    if "partial" in issue.labels or "needs:split" in issue.labels:
        return [
            "a split is proposed; read it, then say yes:",
            f"  dev-org approve {number}",
        ]
    if attempt is not None and attempt.status == "interrupted":
        return ["nothing more is asked of you now", f"  dev-org deliver {number}"]
    return ["nothing is asked of you"]


def show(args: argparse.Namespace) -> int:
    """Show everything about one issue, in the page's row order (CLI-R22).

    ``dev-org show <issue>`` prints the issue, the read line, then the rows
    ``state``, ``waits``, ``ready``, ``attempt``, ``used``, ``branch``,
    ``commits``, ``checks``, ``PR``, ``latest`` and ``you``. A row that does
    not apply yet is left out; a row with no answer yet says so in words.
    """
    number = str(cli_shell.issue_arg(getattr(args, "issue", "") or None, command="show"))
    repo = str(getattr(args, "repo", "roykollensvendsen/dev-org"))
    now = _now()
    try:
        board = _board(repo)
    except Exception as error:
        raise cli_shell.unreachable(
            "the board cannot be read", why=str(error), next_step=f"dev-org show {number}"
        ) from error
    issue = next((item for item in board if item.external_id == number), None)
    if issue is None:
        raise cli_shell.no_such_issue(
            f"#{number} does not exist or is closed",
            why="the board has no open issue with that number",
            next_step="dev-org status",
        )
    store = _store()
    attempts = _attempts_of(store, number)
    attempt = attempts[-1] if attempts else None
    events = _events_of(store, attempt)
    events_of = {item.id: _events_of(store, item) for item in attempts}

    width = cli_view.view_width()
    use_ascii = cli_view.ascii_marks()
    state_mark = cli_view.mark(_state_mark(issue, attempt), ascii_marks=use_ascii)
    lines = [f"{state_mark} #{issue.external_id} {issue.title}", cli_view.read_line(repo, now), ""]

    lines.extend(_row("state", _state_word(issue, attempt, events, now), width))
    if issue.blocked_by:
        waits = _waits(issue, board)
        if waits:
            lines.extend(_row("waits", waits[0], width))
            lines.extend(f"{'':<{_INDENT}}{extra}" for extra in waits[1:])
    if attempt is None:
        lines.extend(_row("ready", _ready(issue), width))
    if attempt is not None:
        lines.extend(_row("attempt", _attempt_row(attempts, attempt, events), width))
        lines.extend(_row("used", _usage(attempts, events_of), width))
        branch = _field(events, "branch")
        lines.extend(_row("branch", str(branch) if branch else "none yet", width))
        lines.extend(_row("commits", _commits(events, now), width))
        lines.extend(_row("checks", _checks(events, now), width))
        lines.extend(_row("PR", _pr(issue, events), width))
        if attempt.status == "running":
            lines.extend(_row("latest", _latest(events), width))
    you = _you(issue, attempt, events)
    lines.extend(_row("you", you[0], width))
    lines.extend(f"{'':<{_INDENT}}{extra}" for extra in you[1:])

    for line in lines:
        cli_shell.result(line)
    return 0


__all__ = ["show"]
