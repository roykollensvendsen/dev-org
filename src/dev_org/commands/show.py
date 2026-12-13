"""The ``show`` command: one issue in full (CLI-R22).

``show`` prints the issue — its mark, number and title — then the read
line, then the rows in the order the command-line page fixes: ``state``
first and ``you`` last, ``waits`` while it waits, ``ready`` before the
first attempt, the attempt's own rows from the first attempt, and
``latest`` while it runs or is quiet. A row with no answer yet says so
in words: ``not reported yet``, ``unknown``, ``none yet``, ``not run
yet`` — never a blank and never a zero that was never measured.

The facts come from the board and the durable log through the seams
below, so the view reads them the same way in production and in a test;
the view's words come from :mod:`dev_org.cli_view`, the vocabulary every
view shares, and the state word from the same reading ``status`` makes.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from dev_org import cli_shell, cli_view, service
from dev_org.commands import status as _status
from dev_org.commands.ready_check import _read_one_issue
from dev_org.core import board as board_core
from dev_org.core import delivery as delivery_core
from dev_org.core import log as log_core
from dev_org.core.show import show_object

if TYPE_CHECKING:
    import argparse

    from dev_org.core.board import BoardIssue
    from dev_org.gateway.local import LocalBoardAdapter
    from dev_org.state.models import Attempt, Event, Task
    from dev_org.state.store import Store

#: How many attempts one delivery may spend before it has failed (DEL-R14).
ATTEMPT_LIMIT = 3

#: The repository the command reads, as ``status`` and ``next`` name it.
REPO = "roykollensvendsen/dev-org"

#: The words for a need that waits on the operator, per kind.
_NEEDS_YOU_INTRO = {
    "question": "a question waits for you:",
    "split": "a split is proposed; read it, then say yes:",
    "stopped": "the attempt was stopped by you:",
}

#: The words an ended attempt's reason takes on the ``attempt`` row.
_ENDED_WORDS = {
    "out_of_time": "out of time",
    "no_change": "the engine changed nothing",
    "engine_died": "the engine ended",
    "local_checks_failed": "local checks failed",
    "pr_checks_failed": "checks failed",
    "conflict": "the branch conflicts with main",
    "no_credit": "no credit",
    "no_access": "the provider refuses the key",
    "provider_limit": "the provider's limit is reached",
    "question": "it stopped to ask",
    "stopped_by_operator": "stopped by the operator",
    "ready_removed": "ready was taken off the issue",
    "issue_closed": "the issue was closed",
    "loop_ended": "the loop went down",
    "pr_closed": "the pull request was closed without a merge",
}


@dataclass(frozen=True)
class Facts:
    """What the durable log and the board know about one issue's rows.

    Every field is the row's content or None, and None means the row says
    its no-answer word. ``attempts`` holds the issue's attempts oldest
    first; the rest describe the newest, which is the one an operator
    asks about.
    """

    attempts: tuple[Attempt, ...] = ()
    attempt_number: int | None = None
    failed: int = 0
    engine: str | None = None
    model: str | None = None
    node: str | None = None
    ended: str | None = None
    used: str | None = None
    cost: str | None = None
    branch: str | None = None
    commits: str | None = None
    checks: str | None = None
    pr: str | None = None
    pr_ref: str | None = None
    latest: str | None = None
    last_sign: datetime | None = None
    #: The outcome of the newest ``delivery.closed`` event (``delivered`` or
    #: ``failed``), or None when the log holds no closing event (t-GH-772).
    #: The state reads it, so an ended delivery no longer shows as running.
    closed_outcome: str | None = None
    you_asks: str | None = None
    you_since: datetime | None = None
    you_commands: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class _Page:
    """What every line needs to know about the moment and where to read."""

    now: datetime
    width: int
    ascii_marks: bool
    repo: str = REPO
    store: Store | None = None


# --------------------------------------------------------------------------
# The seams: the board, the log, the clock. A test replaces each.
# --------------------------------------------------------------------------


def _now() -> datetime:
    """The moment the view is read, in local time."""
    return datetime.now().astimezone()


def _issue(repo: str, number: str) -> BoardIssue | None:
    """One issue as the selector sees it, or None when the board knows none.

    A reader that failed is not an issue that is absent (CLI-R8): when the
    read comes up empty, one REST call tells the two apart, so a rate limit
    or a lost board never reads as "no such issue".
    """
    try:
        issue = _read_one_issue(repo, number)
    except Exception as error:
        raise cli_shell.unreachable(
            "the board cannot be read", why=str(error), next_step="dev-org status"
        ) from error
    if issue is not None:
        return issue
    if _issue_is_known(repo, number):
        raise cli_shell.unreachable(
            "the board cannot be read",
            why=f"issue #{number} could not be read",
            next_step="dev-org status",
        )
    return None


def _issue_is_known(repo: str, number: str) -> bool:
    """Whether the repository's REST endpoint knows the issue.

    True unless GitHub answers a true 404: a timeout, a rate limit or any
    other failure leaves the issue's presence unknown, and an unknown
    presence is never reported as an absence.
    """
    gh = shutil.which("gh")
    if gh is None:
        return True
    try:
        probe = subprocess.run(  # noqa: S603 - gh with our own arguments
            [gh, "api", f"repos/{repo}/issues/{number}", "--jq", ".number"],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
    except OSError, subprocess.TimeoutExpired:
        return True
    if probe.returncode == 0:
        return True
    return "404" not in probe.stderr


def _store() -> Store | None:
    """The durable log, read-only, or None when it cannot be reached."""
    try:
        return service._durable_store(read_only=True)
    except Exception:  # noqa: BLE001 - any failure here is one answer: no log facts
        return None


def _task_of(store: Store | None, number: str) -> Task | None:
    """The stored task an issue number stands for, or None."""
    if store is None:
        return None
    for task in store.all_tasks():
        if _status._issue_number(task.id, task.external_id) == number:
            return task
    return None


def _started_facts(events: list[Event]) -> tuple[str | None, str | None, str | None]:
    """The engine, model and node of an attempt, from its ``session.started``."""
    engine: str | None = None
    model: str | None = None
    node: str | None = None
    for event in events:
        if event.event_type != "session.started":
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        engine = event.source or engine
        if isinstance(payload.get("model"), str):
            model = str(payload["model"])
        if isinstance(payload.get("node"), str):
            node = str(payload["node"])
    return engine, model, node


def _delivery_close(events: list[Event]) -> tuple[str | None, str | None, str | None]:
    """The newest ``delivery.closed`` event's outcome, reason, and last error line.

    The loop closes every delivery it starts with one ``delivery.closed`` event
    (t-GH-772); its newest instance in an attempt's (or a task's) trail is that
    delivery's end. The outcome tells ``show`` the delivery ended and how; the
    reason and the error line say why a failed one stopped.
    """
    outcome: str | None = None
    reason: str | None = None
    error_line: str | None = None
    for event in events:
        if event.event_type != "delivery.closed":
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        candidate = payload.get("outcome")
        if isinstance(candidate, str):
            outcome = candidate
        name = payload.get("reason")
        reason = name if isinstance(name, str) else None
        line = payload.get("error_line")
        error_line = line if isinstance(line, str) else None
    return outcome, reason, error_line


def _closed_ended_word(closed: tuple[str | None, str | None, str | None]) -> str | None:
    """The ended word a closing event names, or None when it closes as delivered.

    The loop's ``delivery.closed`` event names a failed end with its reason and
    the last error line; this renders that end in the attempt's words. A
    delivered close names no failure, so it yields nothing here.
    """
    if not closed or closed[0] != "failed":
        return None
    _outcome, reason, error_line = closed
    if isinstance(error_line, str) and error_line:
        return error_line
    if isinstance(reason, str) and reason:
        return _ENDED_WORDS.get(reason, reason)
    return "it failed"


def _end_facts(
    events: list[Event],
    newest: Attempt,
    *,
    closed: tuple[str | None, str | None, str | None] = (None, None, None),
) -> tuple[str | None, str | None]:
    """How an attempt ended and what the engine reported it used.

    The ended word comes first from the loop's closing event -- the whole
    delivery's end -- and then from the attempt's own end events
    (``delivery.finished`` and ``session.ended``); ``closed`` is the closing
    event when the caller found it on the task rather than the attempt. When
    no end event says how it went, the attempt's stored status names it.
    """
    ended: str | None = None
    reports: list[dict[str, object]] = []
    for event in events:
        payload = event.payload if isinstance(event.payload, dict) else {}
        if event.event_type == "delivery.finished":
            reason = payload.get("reason")
            if isinstance(reason, str) and reason in _ENDED_WORDS:
                ended = _ENDED_WORDS[reason]
        if event.event_type in ("delivery.finished", "session.ended"):
            used = payload.get("used")
            if isinstance(used, dict):
                reports.append(used)
    closed_end = _closed_ended_word(closed)
    if closed_end is not None:
        # The loop's closing event names the failure: its reason word when the
        # reason is a known one, else the last error line -- the concrete why
        # an operator can read, never a bare result code.
        ended = closed_end
    if ended is None:
        ended = _ended_from_status(newest)
    used_text: str | None = None
    if reports:
        line = log_core.used_line(reports)
        used_text = "unknown" if line == "unknown" else cli_view.claimed(line)
    return ended, used_text


def _as_int(value: object) -> int | None:
    """One integer from a payload, ``None`` when it did not carry one."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _as_decimal(value: object) -> Decimal | None:
    """One price as a Decimal, ``None`` when it did not carry one."""
    if isinstance(value, str):
        try:
            return Decimal(value)
        except ArithmeticError:
            return None
    if isinstance(value, int) and not isinstance(value, bool):
        return Decimal(value)
    return None


def _record_cost(payload: dict[str, object]) -> tuple[str, Decimal] | None:
    """The money one usage record cost, or None when the cost is unknown.

    LOG-R34: the cost of a record is its tokens times the price per million
    that held for its model at that moment. A record with no tokens or no
    price has an unknown cost, never 0, so its money is None and the sum
    reports it as at least the known part.
    """
    tokens_in = _as_int(payload.get("tokens_in"))
    tokens_out = _as_int(payload.get("tokens_out"))
    price_in = _as_decimal(payload.get("price_per_million_in"))
    price_out = _as_decimal(payload.get("price_per_million_out"))
    if tokens_in is None or tokens_out is None or price_in is None or price_out is None:
        return None
    currency = payload.get("price_currency")
    if not isinstance(currency, str) or not currency:
        currency = "USD"
    cost = (Decimal(tokens_in) * price_in + Decimal(tokens_out) * price_out) / Decimal(1_000_000)
    return currency, cost


def _issue_cost_line(events: list[Event]) -> str | None:
    """The issue's cost summed over every session and phase (LOG-R34).

    ``None`` means no usage record reached the log at all, so the row says
    ``not reported yet`` or ``unknown`` like the ``used`` row. Otherwise the
    cost is summed over every attempt and phase, failed sessions included; a
    record with missing tokens or a missing price is unknown and never 0, so
    it reads ``at least <money>`` when part of the cost is known and
    ``unknown`` when none of it is.
    """
    usage = [
        event.payload
        for event in events
        if event.event_type == "session.usage" and isinstance(event.payload, dict)
    ]
    if not usage:
        return None
    totals: dict[str, Decimal] = {}
    known = 0
    for payload in usage:
        cost = _record_cost(payload)
        if cost is None:
            continue
        currency, amount = cost
        totals[currency] = totals.get(currency, Decimal(0)) + amount
        known += 1
    if not totals:
        return "unknown"
    line = log_core.format_money(totals)
    return line if known == len(usage) else f"at least {line}"


def _sign_facts(events: list[Event]) -> tuple[str | None, datetime | None]:
    """The newest event's line and the attempt's last sign of life."""
    if not events:
        return None, None
    newest_event = max(events, key=lambda event: event.occurred_at)
    last_sign = newest_event.occurred_at
    payload = newest_event.payload if isinstance(newest_event.payload, dict) else {}
    word = log_core.word_for(newest_event.event_type, payload)
    text = payload.get("files") or payload.get("text") or payload.get("message") or ""
    latest = f"{cli_view.clock(newest_event.occurred_at)} {word}"
    if text:
        latest += f" {text}"
    return latest, last_sign


def _issue_of(number: str) -> BoardIssue | None:
    """The issue itself, for the needs-you reading; None when unreachable."""
    try:
        return _read_one_issue(REPO, number)
    except Exception:  # noqa: BLE001 - the log alone can still answer
        return None


def _blank_issue(number: str) -> BoardIssue:
    """An issue shell, for the needs-you reading when the board is lost."""
    return board_core.BoardIssue(external_id=number, title="", labels=frozenset())


def _question_of(store: Store, task_id: str) -> tuple[str, datetime] | None:
    """The newest question dev-org asked of the engine, with its moment."""
    newest: tuple[str, datetime] | None = None
    for event in store.all_events():
        if event.event_type != "task.question" or event.task_id != task_id:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        text = payload.get("text") or payload.get("question") or payload.get("message")
        if isinstance(text, str) and text.strip():
            newest = (text.strip(), event.occurred_at)
    return newest


def _you_facts(
    store: Store, task: Task, number: str, newest: Attempt
) -> tuple[str | None, datetime | None, tuple[str, ...]]:
    """What is asked of the operator, when the need began, and the command."""
    issue = _issue_of(number) or _blank_issue(number)
    kind = _status._needs_you_kind(issue, newest)
    if kind == "question":
        question = _question_of(store, task.id)
        asks = question[0] if question else None
        since = question[1] if question else None
        return asks, since, (f'dev-org answer {number} "<your answer>"',)
    if kind == "split":
        return None, newest.ended_at, (f"dev-org approve {number}",)
    if kind == "stopped":
        return None, newest.ended_at, (f"dev-org deliver {number}",)
    return None, None, ()


def _facts(store: Store | None, number: str) -> Facts:
    """What the log holds about one issue: its attempts and their rows.

    The newest attempt is the one the rows describe. Its engine, model and
    node come from its ``session.started``; how it ended and what it used
    from its end events; the newest event is the ``latest`` row and the
    last sign of life. What no event holds stays None, and the row says
    so in words.
    """
    if store is None:
        return Facts()
    task = _task_of(store, number)
    if task is None:
        return Facts()
    attempts = sorted(store.attempts_for_task(task.id), key=lambda attempt: attempt.started_at)
    if not attempts:
        return Facts()
    newest = attempts[-1]
    events = store.events_for_attempt(newest.id)
    # The loop writes ``delivery.closed`` on the task, not the attempt; a
    # live store (or a replay that folded it) may hold it on either. When the
    # task held one attempt, that closing event is this attempt's end.
    closed = _delivery_close(events)
    if closed[0] is None and len(attempts) == 1:
        closed = _delivery_close(store.events_for_task(task.id))
    engine, model, node = _started_facts(events)
    ended, used = _end_facts(events, newest, closed=closed)
    latest, last_sign = _sign_facts(events)
    you_asks, you_since, you_commands = _you_facts(store, task, number, newest)
    return Facts(
        attempts=tuple(attempts),
        attempt_number=len(attempts),
        failed=sum(1 for attempt in attempts if attempt.status == "failed"),
        engine=engine,
        model=model,
        node=node,
        ended=ended,
        used=used,
        # The cost is summed over every attempt and phase of the issue, not
        # only the newest attempt's end, so failed sessions still count
        # (LOG-R34).
        cost=_issue_cost_line(store.events_for_task(task.id)),
        branch=delivery_core.delivery_branch(task.id),
        commits=None,
        checks=None,
        pr=None,
        latest=latest,
        last_sign=last_sign,
        closed_outcome=closed[0],
        you_asks=you_asks,
        you_since=you_since,
        you_commands=you_commands,
    )


def _ended_from_status(attempt: Attempt) -> str | None:
    """How an attempt ended when no end event says it: its status, in words."""
    if attempt.status == "waiting":
        return "it stopped to ask"
    if attempt.status == "interrupted":
        return "stopped by the operator"
    if attempt.status == "failed":
        return "it failed"
    return None


# --------------------------------------------------------------------------
# The state: the same reading status makes, in the page's fuller words
# --------------------------------------------------------------------------


def _state_of_gate(issue: BoardIssue) -> str:
    """The state of an issue the log does not know: ready, or what holds it."""
    return "ready" if board_core.eligible(issue) is None else "waiting"


def _state_of_attempt(issue: BoardIssue, attempt: Attempt, facts: Facts, page: _Page) -> str:
    """The state of an issue the log knows: its newest attempt's course."""
    if attempt.status == "running" and facts.closed_outcome is None:
        last_sign = cli_view.local(facts.last_sign) if facts.last_sign else None
        quiet = last_sign is not None and page.now - last_sign >= cli_view.QUIET_AFTER
        return "quiet" if quiet else "running"
    if attempt.status == "failed" or facts.closed_outcome == "failed":
        # The newest delivery.closed (t-GH-772) names a failed end where the
        # attempt's own status is a frozen ``running``: the delivery that
        # failed is no longer running, so the issue reads failed.
        return "failed"
    if issue.has_open_pr:
        return "checking"
    if _status._ended_today(attempt, page.now):
        return "done"
    return _state_of_gate(issue)


def _state_of(issue: BoardIssue, facts: Facts, page: _Page) -> str:
    """The issue's state word: the needs-you kinds first, then the course."""
    attempt = facts.attempts[-1] if facts.attempts else None
    kind = _status._needs_you_kind(issue, attempt)
    if kind == "split":
        return "partial"
    if kind in ("question", "stopped"):
        return "needs you"
    if attempt is not None and attempt.status in ("running", "failed", "completed"):
        return _state_of_attempt(issue, attempt, facts, page)
    return _state_of_gate(issue)


def _in_flight_line(state: str, facts: Facts, page: _Page) -> str:
    """Line two of an issue the log knows: running, quiet, checking, failed, done."""
    attempt = facts.attempts[-1] if facts.attempts else None
    budget = cli_view.limit(_status.ATTEMPT_BUDGET.total_seconds())
    elapsed = ""
    if attempt is not None:
        elapsed = cli_view.duration((page.now - cli_view.local(attempt.started_at)).total_seconds())
    if state == "running":
        seen = ""
        if facts.last_sign is not None:
            seen = f", seen {cli_view.age((page.now - cli_view.local(facts.last_sign)).total_seconds())}"
        return f"running {elapsed} of {budget}{seen}"
    if state == "quiet":
        quiet = ""
        if facts.last_sign is not None:
            quiet = cli_view.duration((page.now - cli_view.local(facts.last_sign)).total_seconds())
        return f"quiet{(' ' + quiet) if quiet else ''}, running {elapsed} of {budget}"
    if state == "checking":
        waited = ""
        if attempt is not None and attempt.ended_at is not None:
            waited = cli_view.duration((page.now - cli_view.local(attempt.ended_at)).total_seconds())
        return f"checking{(' ' + waited) if waited else ''}: {facts.pr_ref or 'pull request open'}"
    if state == "failed":
        return f"failed{(': ' + facts.ended) if facts.ended else ''}"
    when = ""
    if attempt is not None and attempt.ended_at is not None:
        when = f": {cli_view.clock(attempt.ended_at)}"
    return f"done{when}"


def _needs_you_line(issue: BoardIssue, facts: Facts, page: _Page) -> str:
    """Line two of a needs-you issue: what waits, and since when or at what."""
    attempt = facts.attempts[-1] if facts.attempts else None
    kind = _status._needs_you_kind(issue, attempt)
    if kind == "stopped":
        at = cli_view.clock(facts.you_since) if facts.you_since is not None else ""
        return f"needs you: stopped by you at {at}".rstrip()
    if facts.you_since is not None:
        asked = cli_view.age((page.now - cli_view.local(facts.you_since)).total_seconds())
        return f"needs you: asked {asked}"
    return "needs you: a question waits"


def _gate_state_line(issue: BoardIssue, facts: Facts, state: str, page: _Page) -> str:
    """Line two of an issue the gates hold: partial, needs you, ready, waiting."""
    if state == "partial":
        since = (
            cli_view.moment_short(facts.you_since, now=page.now)
            if facts.you_since is not None
            else "since an earlier attempt"
        )
        cause = f"{facts.ended}, " if facts.ended else ""
        return f"partial since {since}: {cause}must be split"
    if state == "needs you":
        return _needs_you_line(issue, facts, page)
    if state == "ready":
        band = f", priority {board_core.priority_of(issue)}" if _status._has_priority(issue) else ""
        return f"ready{band}"
    blockers = board_core.open_dependencies(issue)
    if blockers:
        return f"waiting for #{min(blockers, key=int)} to merge"
    if board_core.READY_LABEL not in issue.labels:
        return "waiting to be marked ready"
    return "waiting for its list of files"


def _state_line(issue: BoardIssue, facts: Facts, state: str, page: _Page) -> str:
    """Line two of the issue and the ``state`` row: the word, then the fact."""
    if state in ("running", "quiet", "checking", "failed", "done"):
        return _in_flight_line(state, facts, page)
    return _gate_state_line(issue, facts, state, page)


# --------------------------------------------------------------------------
# The rows: one label, its text wrapped under it, in the page's order
# --------------------------------------------------------------------------


def _row(label: str, text: str, width: int) -> list[str]:
    """One row: its label in nine columns, its text wrapped under itself."""
    prefix = f"{label:<9}"
    room = max(width - len(prefix), 1)
    wrapped = cli_view.wrap(text, room)
    lines = [prefix + wrapped[0]]
    lines.extend(" " * len(prefix) + line for line in wrapped[1:])
    return lines


def _title_lines(issue: BoardIssue, state: str, page: _Page) -> list[str]:
    """The issue's first lines: mark, number and title, wrapped, never cut."""
    mark = cli_view.mark(state, ascii_marks=page.ascii_marks)
    prefix = f"{mark} #{issue.external_id} "
    room = max(page.width - cli_view.display_width(prefix), 1)
    wrapped = cli_view.wrap(issue.title, room)
    lines = [prefix + wrapped[0]]
    lines.extend("  " + line for line in wrapped[1:])
    return lines


def _ready_line(issue: BoardIssue) -> str:
    """The ``ready`` row: how many of the three gates hold, and which miss."""
    blockers = board_core.open_dependencies(issue)
    gates = (
        ("marked ready", board_core.READY_LABEL in issue.labels, "it is not marked ready"),
        ("lists its files", board_core.has_expected_files(issue.body), "it does not list its files"),
        ("depends on nothing open", not blockers, ""),
    )
    held = [name for name, ok, _ in gates if ok]
    missing: list[str] = []
    for name, ok, word in gates:
        if ok:
            continue
        if name == "depends on nothing open":
            missing.append(f"#{min(blockers, key=int)} is still open")
        else:
            missing.append(word)
    text = f"{len(held)} of {len(gates)}: {', '.join(held)}"
    if missing:
        text += "; missing: " + "; ".join(missing)
    return text


def _attempt_line(facts: Facts) -> str:
    """The ``attempt`` row: its number, the failures of the limit, who runs it."""
    number = facts.attempt_number if facts.attempt_number is not None else max(len(facts.attempts), 1)
    engine = facts.engine or "unknown"
    model = facts.model or "unknown"
    node = facts.node or "unknown"
    text = f"{number}, {facts.failed} of {ATTEMPT_LIMIT} failed: {engine}, {model}, {node}"
    if facts.ended:
        text += f"; {facts.ended}"
    return text


def _used_line(facts: Facts) -> str:
    """The ``used`` row: what the engine reported, or the page's no-answer words."""
    if facts.used:
        return facts.used
    attempt = facts.attempts[-1] if facts.attempts else None
    if attempt is not None and attempt.ended_at is not None:
        return "unknown"
    return "not reported yet"


def _cost_line(facts: Facts) -> str:
    """The ``cost`` row: what the issue cost, or the page's no-answer words (LOG-R34)."""
    if facts.cost:
        return facts.cost
    attempt = facts.attempts[-1] if facts.attempts else None
    if attempt is not None and attempt.ended_at is not None:
        return "unknown"
    return "not reported yet"


def _waits_rows(issue: BoardIssue, page: _Page) -> list[str]:
    """The ``waits`` row: what it waits for, the issue shown as its own two lines."""
    blockers = board_core.open_dependencies(issue)
    blocker_number = min(blockers, key=int)
    blocker = _issue(page.repo, blocker_number)
    if blocker is None:
        return _row("waits", f"#{blocker_number}", page.width)
    blocker_facts = _facts(page.store, blocker_number)
    blocker_state = _state_of(blocker, blocker_facts, page)
    mark = cli_view.mark(blocker_state, ascii_marks=page.ascii_marks)
    prefix = f"{mark} #{blocker.external_id} "
    room = max(page.width - 9 - cli_view.display_width(prefix), 1)
    title = cli_view.cut(blocker.title, room, ascii_marks=page.ascii_marks)
    lines = [f"{'waits':<9}" + prefix + title]
    state_line = _state_line(blocker, blocker_facts, blocker_state, page)
    lines.extend(" " * 9 + line for line in cli_view.wrap(state_line, max(page.width - 9, 1)))
    return lines


def _you_rows(issue: BoardIssue, facts: Facts, state: str, page: _Page) -> list[str]:
    """The ``you`` row: what is asked in full, then the command; or nothing."""
    if state not in ("partial", "needs you"):
        return _row("you", "nothing is asked of you", page.width)
    attempt = facts.attempts[-1] if facts.attempts else None
    kind = _status._needs_you_kind(issue, attempt)
    intro = _NEEDS_YOU_INTRO.get(kind or "", "what is asked of you:")
    lines = _row("you", intro, page.width)
    if facts.you_asks:
        for ask in facts.you_asks.split("\n"):
            if not ask.strip():
                continue
            wrapped = cli_view.wrap(ask, max(page.width - 9, 1))
            lines.extend(" " * 9 + line for line in wrapped)
    for command in facts.you_commands:
        lines.append(f"  {command}")
    return lines


def _rows(issue: BoardIssue, facts: Facts, page: _Page) -> list[str]:
    """Every row in the order the page fixes, each in the page's words."""
    state = _state_of(issue, facts, page)
    lines = _row("state", _state_line(issue, facts, state, page), page.width)
    if state == "waiting" and board_core.open_dependencies(issue):
        lines.extend(_waits_rows(issue, page))
    if not facts.attempts:
        lines.extend(_row("ready", _ready_line(issue), page.width))
    if facts.attempts:
        lines.extend(_row("attempt", _attempt_line(facts), page.width))
        lines.extend(_row("used", _used_line(facts), page.width))
        lines.extend(_row("cost", _cost_line(facts), page.width))
        lines.extend(_row("branch", facts.branch or "unknown", page.width))
        lines.extend(_row("commits", facts.commits or "none yet", page.width))
        lines.extend(_row("checks", facts.checks or "not run yet", page.width))
        pr = facts.pr or ("none yet" if not issue.has_open_pr else "unknown")
        lines.extend(_row("PR", pr, page.width))
    if state in ("running", "quiet"):
        lines.extend(_row("latest", facts.latest or "unknown", page.width))
    lines.extend(_you_rows(issue, facts, state, page))
    return lines


# --------------------------------------------------------------------------
# The command
# --------------------------------------------------------------------------


def _json_show(args: argparse.Namespace) -> int:
    """BOARD-R41's ``show --json``: one ``dev-org.issue.v1`` object.

    Reuses the CLI-R22 board read for the rows' facts, but the board-owned
    fields and the ``dev-org.issue.v1`` schema come from :mod:`core.show`
    (BOARD-R41), which ``--json`` alone carries. When the issue has a pull
    request, the object's ``pull_request`` member is the
    ``dev-org.pull-request.v1`` object of GIT-R26, drawn from the GitHub
    seam; a value dev-org could not read there is ``null`` or ``unknown``.
    A fact that cannot be known is ``null``; ``dev-org show 21`` (a pull
    request) and ``dev-org show 99`` (no issue) say so and exit with code 1.
    """
    number = str(cli_shell.issue_arg(getattr(args, "issue", "") or None, command="show"))
    repo = str(getattr(args, "repo", REPO))
    row = _board_row(repo, number)
    if row is None:
        absent = {"schema": "dev-org.issue.v1", "issue": int(number), "exists": False}
        print(json.dumps(absent))  # noqa: T201
        return 1
    obj = show_object(row, issue=int(number), rows=_board_rows(repo))
    pr = _pull_request_member(int(number))
    if pr is not None:
        obj["pull_request"] = pr
    print(json.dumps(obj))  # noqa: T201
    return 0


def _pull_request_member(issue: int) -> dict[str, object] | None:
    """The issue's ``dev-org.pull-request.v1`` object, or None when it has none.

    Only an issue with an open or merged pull request carries the member; an
    issue dev-org has not opened a pull request for has no ``pull_request``
    key at all (GIT-R26). The GitHub seam (``DEVORG_GITHUB_DIR``) or the
    real GitHub adapter is the source of the GitHub-read fields; every value
    it cannot read is ``null``/``unknown``.
    """
    from dev_org.gateway.github_dir import GitHubDirAdapter  # noqa: PLC0415 - composition edge

    directory = _github_dir_env()
    if directory:
        adapter = GitHubDirAdapter(directory)
        branch = _branch_for_issue(adapter, issue)
        if not branch:
            return None
        pr_number = _pr_number_for_branch(adapter, branch)
        if pr_number is None:
            return None
        record = adapter.read_pr(pr_number)
        return _from_seam(record, issue=issue, branch=branch, pr_number=pr_number)
    return None


def _github_dir_env() -> str | None:
    """The ``DEVORG_GITHUB_DIR`` setting, or None when it is not set."""
    import os  # noqa: PLC0415 - the seam is named by environment at command time

    return os.environ.get("DEVORG_GITHUB_DIR") or None


def _branch_for_issue(adapter: object, issue: int) -> str | None:
    """The delivery branch for an issue, read back from the seam's pull requests.

    The branch derives from the issue (``devorg/<issue>-<slug>``), but the
    slug is the issue title's words, which the pull-request seam holds. This
    finds the first pull request whose branch names the issue, so the show
    command needs no separate slug source.
    """
    all_prs = getattr(adapter, "_all_prs", None)
    openings = all_prs() if callable(all_prs) else {}
    prefixes = (f"devorg/{issue}-", f"devorg-t-GH-{issue}-")
    for opening in openings.values():
        branch = str((opening or {}).get("headRefName") or "")
        if branch.startswith(prefixes):
            return branch
    return None


def _pr_number_for_branch(adapter: object, branch: str) -> str | None:
    """The pull request number for a branch, whether open or merged.

    ``find_pr`` matches only an open pull request, but ``show`` reads a merged
    pull request too (GIT-E16 reads the object after the merge). This scans the
    seam's pull requests for the branch whatever its state.
    """
    all_prs = getattr(adapter, "_all_prs", None)
    openings = all_prs() if callable(all_prs) else {}
    for number, opening in openings.items():
        if str((opening or {}).get("headRefName") or "") == branch:
            return str(number)
    return None


def _from_seam(record: Mapping[str, object], *, issue: int, branch: str, pr_number: str) -> dict[str, object]:
    """One ``dev-org.pull-request.v1`` object from the seam's PR record.

    ``author``, ``draft``, ``labels`` and the merged state come from GitHub
    (the seam's ``pulls/<n>.json``); the rest of the object is dev-org's own
    record and so stays known. A value GitHub alone could report — the
    opener's identity when the seam does not hold it — reads ``null``.
    """
    from datetime import UTC, datetime  # noqa: PLC0415 - a read stamps its own moment

    from dev_org.core.pull_request import merge_object, pull_request_object  # noqa: PLC0415 - the object builder

    state = str((record or {}).get("state") or "")
    merged = state == "MERGED"
    raw_labels = (record or {}).get("labels")
    if isinstance(raw_labels, list):
        labels = [str(label.get("name") or label) for label in raw_labels if isinstance(label, Mapping)]
    else:
        labels = None
    return pull_request_object(
        number=pr_number,
        issue=issue,
        read_at=datetime.now(UTC).isoformat(),
        github="ok",
        maker="dev-org",
        author=None,
        opened_at=None,
        title=str((record or {}).get("title") or ""),
        branch=branch,
        protected=None,
        outcome="complete",
        draft=bool((record or {}).get("isDraft") or False),
        labels=labels,
        last_line=None,
        needs_you=None,
        criteria=None,
        local_checks=None,
        checks=None,
        merge=merge_object(
            state="merged" if merged else "waits_for_checks",
            at=None,
            by=None,
            method="rebase" if merged else None,
            rule=None,
            approved_by=None,
        ),
        commits=None,
    )


def _local_board(directory: str) -> LocalBoardAdapter:
    """The file-backed board adapter for ``dev-org show --repo local:<dir>``."""
    from dev_org.gateway.local import LocalBoard, LocalBoardAdapter  # noqa: PLC0415 - composition edge

    return LocalBoardAdapter(board=LocalBoard(directory))


def _board_row(repo: str, number: str) -> dict[str, object] | None:
    """The issue as the board holds it, or None when it does not exist."""
    if repo.startswith("local:"):
        try:
            return _local_board(repo.removeprefix("local:")).read_issue(number)
        except KeyError:
            return None
    app_id = service._read_key("GITHUB_APP_ID")
    if not app_id or not service.PEM_FILE.exists():
        raise cli_shell.unreachable(
            "the GitHub board cannot be read",
            why="no GitHub App credentials are set up here",
            next_step="dev-org doctor",
        )
    from dev_org.gateway.github import GitHubAdapter  # noqa: PLC0415 - composition edge

    adapter = GitHubAdapter(app_id=int(app_id), private_key_path=service.PEM_FILE, repo=repo)
    try:
        return adapter.read_issue(number)
    except Exception as error:
        raise cli_shell.unreachable(
            "the board cannot be read", why=str(error), next_step="dev-org status"
        ) from error


def _board_rows(repo: str) -> list[dict[str, object]]:
    """Every issue the board holds, for an epic's children."""
    if not repo.startswith("local:"):
        return []
    try:
        return _local_board(repo.removeprefix("local:")).fetch_changes()
    except Exception:  # noqa: BLE001 - an epic without a readable board says so as null
        return []


def _human_view(number: str, obj: dict[str, object]) -> str:
    """The issue's board-owned fields, one per line, for people (BOARD-R41)."""
    lines = [f"#{number} {obj.get('title') or ''}".rstrip()]
    labels = obj.get("labels")
    label_text = ", ".join(str(label) for label in labels) if isinstance(labels, list) else ""
    fields = [
        ("type", obj.get("type")),
        ("labels", label_text),
        ("priority", obj.get("priority")),
        ("epic", f"#{obj['epic']}" if obj.get("epic") else None),
        ("milestone", obj.get("milestone")),
        ("closed_as", obj.get("closed_as")),
        ("marked_ready", obj.get("marked_ready")),
    ]
    for name, value in fields:
        if value not in (None, "", []):
            lines.append(f"  {name:<12} {value}")
    children = obj.get("children")
    if isinstance(children, dict):
        lines.append(
            f"  children     {children['done']} of {children['total']} done"
            f", {children['open']} open (cap {children['cap']})"
        )
    return "\n".join(lines) + "\n"


def show(args: argparse.Namespace) -> int:
    """One issue: state, attempts, pull request, checks, what it waits for.

    ``dev-org show <issue>`` prints the issue — mark, number and title —
    the read line, then the rows in the page's order: state first, you
    last, waits while it waits, ready before the first attempt, the
    attempt's own rows from the first attempt, and latest while it runs
    or is quiet. A row with no answer yet says so in words. It changes
    nothing; an unknown issue is the error of CLI-E13 with exit 1.
    ``--json`` prints the issue as ``dev-org.issue.v1`` (BOARD-R41).
    """
    if getattr(args, "json", False):
        return _json_show(args)
    number = str(cli_shell.issue_arg(getattr(args, "issue", None), command="show"))
    repo = str(getattr(args, "repo", REPO))
    if repo.startswith("local:"):
        row = _board_row(repo, number)
        if row is None:
            raise cli_shell.no_such_issue(
                f"#{number} does not exist",
                why="GitHub knows no issue with that number",
                next_step="dev-org status",
            )
        obj = show_object(row, issue=int(number), rows=_board_rows(repo))
        print(_human_view(number, obj))  # noqa: T201
        return 0
    issue = _issue(REPO, number)
    if issue is None:
        raise cli_shell.no_such_issue(
            f"{REPO} has no issue #{number}",
            why="GitHub knows no issue with that number",
            next_step="dev-org status",
        )
    page = _Page(
        now=_now(),
        width=cli_view.view_width(narrow=bool(getattr(args, "narrow", False))),
        ascii_marks=cli_view.ascii_marks(),
        store=_store(),
    )
    facts = _facts(page.store, number)
    state = _state_of(issue, facts, page)

    lines = _title_lines(issue, state, page)
    lines.extend(cli_view.wrap(cli_view.read_line(REPO, page.now), page.width))
    lines.append("")
    lines.extend(_rows(issue, facts, page))
    for line in lines:
        cli_shell.result(line)
    return 0


__all__ = ["Facts", "show"]
