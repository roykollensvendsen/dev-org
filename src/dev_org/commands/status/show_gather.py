"""The facts ``show`` reads about one issue, as plain data (CLI-R22).

This module reads; :mod:`dev_org.commands.status.show_render` writes. The
facts come from the board and the durable log through the seams below, so
the view reads them the same way in production and in a test. Nothing here
prints: :func:`gather` returns a :class:`Shown`, and the JSON readers
return the issue's object, and the renderer turns either into text.

The state word is read here too, because it is the same reading ``status``
makes, and because it decides what else is read: only an issue that waits
has its blocker read from the board.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol

from dev_org import cli_shell, cli_view, gh_auth, service, settings
from dev_org.commands.ready_check import _read_one_issue
from dev_org.commands.status.gather import _ended_today, _issue_number, _needs_you_kind
from dev_org.core import board as board_core
from dev_org.core import log as log_core
from dev_org.core.branches import delivery_branch
from dev_org.core.show import show_object
from dev_org.state.store import AttemptStore, EventStore, TaskStore

if TYPE_CHECKING:
    from dev_org.core.board import BoardIssue
    from dev_org.gateway.local import LocalBoardAdapter
    from dev_org.state.models import Attempt, Event, Task


class IssueRecords(TaskStore, AttemptStore, Protocol):
    """The stored issues and their attempts: all ``next`` and ``transcript`` read."""


class ShownRecords(IssueRecords, EventStore, Protocol):
    """The issues, attempts and events the facts of ``show`` are read from."""


#: The repository the command reads, as ``status`` and ``next`` name it.
REPO = "roykollensvendsen/dev-org"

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
    you_asks: str | None = None
    you_since: datetime | None = None
    you_commands: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Page:
    """What every line needs to know about the moment and the screen."""

    now: datetime
    width: int
    ascii_marks: bool
    repo: str = REPO


@dataclass(frozen=True)
class Blocker:
    """The open issue a waiting issue waits for, read as its own two lines.

    ``issue`` is None when the board knows no such issue; the row then
    names only its number.
    """

    number: str
    issue: BoardIssue | None = None
    facts: Facts = field(default_factory=Facts)
    state: str = ""


@dataclass(frozen=True)
class Shown:
    """Everything ``dev-org show <issue>`` prints, gathered and not yet written."""

    issue: BoardIssue
    facts: Facts
    state: str
    page: Page
    blocker: Blocker | None = None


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
        probe = gh_auth.run_gh(
            [gh, "api", f"repos/{repo}/issues/{number}", "--jq", ".number"], repo=repo, timeout=15
        )
    except OSError, subprocess.TimeoutExpired:
        return True
    if probe.returncode == 0:
        return True
    return "404" not in probe.stderr


def _store() -> ShownRecords | None:
    """The durable log, read-only, or None when it cannot be reached."""
    try:
        return service._durable_store(read_only=True)
    except Exception:  # noqa: BLE001 - any failure here is one answer: no log facts
        return None


def _task_of(store: TaskStore | None, number: str) -> Task | None:
    """The stored task an issue number stands for, or None."""
    if store is None:
        return None
    for task in store.all_tasks():
        if _issue_number(task.id, task.external_id) == number:
            return task
    return None


# --------------------------------------------------------------------------
# The facts of one issue's newest attempt
# --------------------------------------------------------------------------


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


def _end_events(events: list[Event]) -> tuple[str | None, list[dict[str, object]]]:
    """The ended words the end events name, and every usage report they carry."""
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
    return ended, reports


def _end_facts(events: list[Event], newest: Attempt) -> tuple[str | None, str | None]:
    """How an attempt ended and what the engine reported it used."""
    ended, reports = _end_events(events)
    if ended is None:
        ended = _ended_from_status(newest)
    used_text: str | None = None
    if reports:
        line = log_core.used_line(reports)
        used_text = "unknown" if line == "unknown" else cli_view.claimed(line)
    return ended, used_text


def _ended_from_status(attempt: Attempt) -> str | None:
    """How an attempt ended when no end event says it: its status, in words."""
    if attempt.status == "waiting":
        return "it stopped to ask"
    if attempt.status == "interrupted":
        return "stopped by the operator"
    if attempt.status == "failed":
        return "it failed"
    return None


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


def _question_of(store: EventStore, task_id: str) -> tuple[str, datetime] | None:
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
    store: EventStore, task: Task, number: str, newest: Attempt
) -> tuple[str | None, datetime | None, tuple[str, ...]]:
    """What is asked of the operator, when the need began, and the command."""
    issue = _issue_of(number) or _blank_issue(number)
    kind = _needs_you_kind(issue, newest)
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


def _facts(store: ShownRecords | None, number: str) -> Facts:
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
    engine, model, node = _started_facts(events)
    ended, used = _end_facts(events, newest)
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
        branch=delivery_branch(task.id),
        commits=None,
        checks=None,
        pr=None,
        latest=latest,
        last_sign=last_sign,
        you_asks=you_asks,
        you_since=you_since,
        you_commands=you_commands,
    )


# --------------------------------------------------------------------------
# The state: the same reading status makes, in the page's fuller words
# --------------------------------------------------------------------------


def _state_of_gate(issue: BoardIssue) -> str:
    """The state of an issue the log does not know: ready, or what holds it."""
    return "ready" if board_core.eligible(issue) is None else "waiting"


def _state_of_attempt(issue: BoardIssue, attempt: Attempt, facts: Facts, page: Page) -> str:
    """The state of an issue the log knows: its newest attempt's course."""
    if attempt.status == "running":
        last_sign = cli_view.local(facts.last_sign) if facts.last_sign else None
        quiet = last_sign is not None and page.now - last_sign >= cli_view.QUIET_AFTER
        return "quiet" if quiet else "running"
    if attempt.status == "failed":
        return "failed"
    if issue.has_open_pr:
        return "checking"
    if _ended_today(attempt, page.now):
        return "done"
    return _state_of_gate(issue)


def _state_of(issue: BoardIssue, facts: Facts, page: Page) -> str:
    """The issue's state word: the needs-you kinds first, then the course."""
    attempt = facts.attempts[-1] if facts.attempts else None
    kind = _needs_you_kind(issue, attempt)
    if kind == "split":
        return "partial"
    if kind in ("question", "stopped"):
        return "needs you"
    if attempt is not None and attempt.status in ("running", "failed", "completed"):
        return _state_of_attempt(issue, attempt, facts, page)
    return _state_of_gate(issue)


# --------------------------------------------------------------------------
# The whole page's facts
# --------------------------------------------------------------------------


def _blocker(issue: BoardIssue, state: str, store: ShownRecords | None, page: Page) -> Blocker | None:
    """The issue a waiting issue waits for, read only while it waits."""
    if state != "waiting":
        return None
    blockers = board_core.open_dependencies(issue)
    if not blockers:
        return None
    number = min(blockers, key=int)
    blocker = _issue(page.repo, number)
    if blocker is None:
        return Blocker(number=number)
    blocker_facts = _facts(store, number)
    return Blocker(
        number=number,
        issue=blocker,
        facts=blocker_facts,
        state=_state_of(blocker, blocker_facts, page),
    )


def gather(number: str, *, narrow: bool) -> Shown:
    """Every fact ``dev-org show <issue>`` prints, read and not yet written.

    An unknown issue is the error of CLI-E13; a board that cannot be read
    is never reported as an absent issue (CLI-R8).
    """
    issue = _issue(REPO, number)
    if issue is None:
        raise cli_shell.no_such_issue(
            f"{REPO} has no issue #{number}",
            why="GitHub knows no issue with that number",
            next_step="dev-org status",
        )
    page = Page(
        now=_now(),
        width=cli_view.view_width(narrow=narrow),
        ascii_marks=cli_view.ascii_marks(),
    )
    store = _store()
    facts = _facts(store, number)
    state = _state_of(issue, facts, page)
    return Shown(
        issue=issue,
        facts=facts,
        state=state,
        page=page,
        blocker=_blocker(issue, state, store, page),
    )


# --------------------------------------------------------------------------
# The board-owned object of BOARD-R41, for ``--json`` and a local board
# --------------------------------------------------------------------------


def issue_object(repo: str, number: str) -> dict[str, object] | None:
    """The issue's ``dev-org.issue.v1`` object, or None when it does not exist.

    When the issue has a pull request, the object's ``pull_request`` member
    is the ``dev-org.pull-request.v1`` object of GIT-R26, drawn from the
    GitHub seam (BOARD-R41).
    """
    row = _board_row(repo, number)
    if row is None:
        return None
    obj = show_object(row, issue=int(number), rows=_board_rows(repo))
    pr = _pull_request_member(int(number))
    if pr is not None:
        obj["pull_request"] = pr
    return obj


def local_object(repo: str, number: str) -> dict[str, object]:
    """The issue's object on a local board, for people; CLI-E13 when absent."""
    row = _board_row(repo, number)
    if row is None:
        raise cli_shell.no_such_issue(
            f"#{number} does not exist",
            why="GitHub knows no issue with that number",
            next_step="dev-org status",
        )
    return show_object(row, issue=int(number), rows=_board_rows(repo))


def _pull_request_member(issue: int) -> dict[str, object] | None:
    """The issue's ``dev-org.pull-request.v1`` object, or None when it has none.

    Only an issue with an open or merged pull request carries the member; an
    issue dev-org has not opened a pull request for has no ``pull_request``
    key at all (GIT-R26). The GitHub seam (``DEVORG_GITHUB_DIR``) or the
    real GitHub adapter is the source of the GitHub-read fields; every value
    it cannot read is ``null``/``unknown``.
    """
    from dev_org.gateway.github_dir import GitHubDirAdapter  # noqa: PLC0415 - composition edge

    directory = os.environ.get("DEVORG_GITHUB_DIR") or None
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
    from dev_org.core.pull_request import merge_object, pull_request_object  # noqa: PLC0415 - the object builder

    record = record or {}
    merged = str(record.get("state") or "") == "MERGED"
    return pull_request_object(
        number=pr_number,
        issue=issue,
        read_at=datetime.now(UTC).isoformat(),
        github="ok",
        maker="dev-org",
        author=None,
        opened_at=None,
        title=str(record.get("title") or ""),
        branch=branch,
        protected=None,
        outcome="complete",
        draft=bool(record.get("isDraft") or False),
        labels=_seam_labels(record),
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


def _seam_labels(record: Mapping[str, object]) -> list[str] | None:
    """The pull request's label names as the seam holds them, or None when it holds none."""
    raw_labels = record.get("labels")
    if not isinstance(raw_labels, list):
        return None
    return [str(label.get("name") or label) for label in raw_labels if isinstance(label, Mapping)]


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
    app_id = settings.read_key("GITHUB_APP_ID")
    if not app_id or not settings.PEM_FILE.exists():
        raise cli_shell.unreachable(
            "the GitHub board cannot be read",
            why="no GitHub App credentials are set up here",
            next_step="dev-org doctor",
        )
    from dev_org.gateway.github import GitHubAdapter  # noqa: PLC0415 - composition edge

    adapter = GitHubAdapter(app_id=int(app_id), private_key_path=settings.PEM_FILE, repo=repo)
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


__all__ = ["REPO", "Blocker", "Facts", "Page", "Shown", "gather", "issue_object", "local_object"]
