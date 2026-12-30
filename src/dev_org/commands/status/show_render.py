"""The text ``show`` prints about one issue (CLI-R22).

:mod:`dev_org.commands.status.show_gather` reads the facts; this module
only writes them. It prints the issue — its mark, number and title — then
the read line, then the rows in the order the command-line page fixes:
``state`` first and ``you`` last, ``waits`` while it waits, ``ready``
before the first attempt, the attempt's own rows from the first attempt,
and ``latest`` while it runs or is quiet. A row with no answer yet says so
in words: ``not reported yet``, ``unknown``, ``none yet``, ``not run
yet`` — never a blank and never a zero that was never measured.

Nothing here reads the board, the log or the clock: every function takes
the gathered data, so a test renders a page without calling GitHub. The
words come from :mod:`dev_org.cli_view`, the vocabulary every view shares.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import cli_view
from dev_org.commands.status.gather import ATTEMPT_BUDGET, _needs_you_kind
from dev_org.commands.status.render import _has_priority
from dev_org.core import status_door
from dev_org.core.labels import READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from dev_org.commands.status.show_gather import Blocker, Facts, Page, Shown
    from dev_org.core.status_door import BoardIssue

#: How many attempts one delivery may spend before it has failed (DEL-R14).
ATTEMPT_LIMIT = 3

#: The words for a need that waits on the operator, per kind.
_NEEDS_YOU_INTRO = {
    "question": "a question waits for you:",
    "split": "a split is proposed; read it, then say yes:",
    "stopped": "the attempt was stopped by you:",
}


# --------------------------------------------------------------------------
# Line two: the state word, then the fact behind it
# --------------------------------------------------------------------------


def _seconds_since(moment: datetime, page: Page) -> float:
    """How long ago a moment was, seen from the page's own moment."""
    return (page.now - cli_view.local(moment)).total_seconds()


def _ran_for(facts: Facts, page: Page) -> str:
    """How long the newest attempt has run, and the budget it runs against."""
    budget = cli_view.limit(ATTEMPT_BUDGET.total_seconds())
    elapsed = cli_view.duration(_seconds_since(facts.attempts[-1].started_at, page)) if facts.attempts else ""
    return f"{elapsed} of {budget}"


def _ended_at(facts: Facts) -> datetime | None:
    """When the newest attempt ended, or None while none has ended."""
    return facts.attempts[-1].ended_at if facts.attempts else None


def _running_line(facts: Facts, page: Page) -> str:
    """Line two of a running issue: how long it ran, and its last sign."""
    seen = ""
    if facts.last_sign is not None:
        seen = f", seen {cli_view.age(_seconds_since(facts.last_sign, page))}"
    return f"running {_ran_for(facts, page)}{seen}"


def _quiet_line(facts: Facts, page: Page) -> str:
    """Line two of a quiet issue: how long it has been quiet, then how long it ran."""
    quiet = ""
    if facts.last_sign is not None:
        quiet = cli_view.duration(_seconds_since(facts.last_sign, page))
    return f"quiet{(' ' + quiet) if quiet else ''}, running {_ran_for(facts, page)}"


def _checking_line(facts: Facts, page: Page) -> str:
    """Line two of an issue whose pull request is being checked."""
    ended_at = _ended_at(facts)
    waited = cli_view.duration(_seconds_since(ended_at, page)) if ended_at is not None else ""
    return f"checking{(' ' + waited) if waited else ''}: {facts.pr_ref or 'pull request open'}"


def _failed_line(facts: Facts, _page: Page) -> str:
    """Line two of a failed issue: how its newest attempt ended."""
    return f"failed{(': ' + facts.ended) if facts.ended else ''}"


def _done_line(facts: Facts, _page: Page) -> str:
    """Line two of a done issue: when its newest attempt ended."""
    ended_at = _ended_at(facts)
    return f"done{f': {cli_view.clock(ended_at)}' if ended_at is not None else ''}"


#: Line two of an issue the log knows, per state word; any other word reads as done.
_IN_FLIGHT_LINES: dict[str, Callable[[Facts, Page], str]] = {
    "running": _running_line,
    "quiet": _quiet_line,
    "checking": _checking_line,
    "failed": _failed_line,
}


def _in_flight_line(state: str, facts: Facts, page: Page) -> str:
    """Line two of an issue the log knows: running, quiet, checking, failed, done."""
    return _IN_FLIGHT_LINES.get(state, _done_line)(facts, page)


def _needs_you_line(issue: BoardIssue, facts: Facts, page: Page) -> str:
    """Line two of a needs-you issue: what waits, and since when or at what."""
    attempt = facts.attempts[-1] if facts.attempts else None
    kind = _needs_you_kind(issue, attempt)
    if kind == "stopped":
        at = cli_view.clock(facts.you_since) if facts.you_since is not None else ""
        return f"needs you: stopped by you at {at}".rstrip()
    if facts.you_since is not None:
        asked = cli_view.age((page.now - cli_view.local(facts.you_since)).total_seconds())
        return f"needs you: asked {asked}"
    return "needs you: a question waits"


def _gate_state_line(issue: BoardIssue, facts: Facts, state: str, page: Page) -> str:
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
        band = f", priority {status_door.priority_of(issue)}" if _has_priority(issue) else ""
        return f"ready{band}"
    return _waiting_line(issue, facts)


def _waiting_line(issue: BoardIssue, facts: Facts) -> str:
    """Line two of a waiting issue: the first gate that holds it."""
    blockers = status_door.open_dependencies(issue)
    if blockers:
        return f"waiting for #{min(blockers, key=int)} to merge"
    if READY_LABEL not in issue.labels:
        return "waiting to be marked ready"
    if facts.engine_hold:
        return "waiting: its engine label cannot be followed"
    return "waiting for its list of files"


def _state_line(issue: BoardIssue, facts: Facts, state: str, page: Page) -> str:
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


def _title_lines(issue: BoardIssue, state: str, page: Page) -> list[str]:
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
    blockers = status_door.open_dependencies(issue)
    gates = (
        ("marked ready", READY_LABEL in issue.labels, "it is not marked ready"),
        ("lists its files", bool(status_door.expected_files(issue.body)), "it does not list its files"),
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


def _waits_rows(blocker: Blocker, page: Page) -> list[str]:
    """The ``waits`` row: what it waits for, the issue shown as its own two lines."""
    if blocker.issue is None:
        return _row("waits", f"#{blocker.number}", page.width)
    mark = cli_view.mark(blocker.state, ascii_marks=page.ascii_marks)
    prefix = f"{mark} #{blocker.issue.external_id} "
    room = max(page.width - 9 - cli_view.display_width(prefix), 1)
    title = cli_view.cut(blocker.issue.title, room, ascii_marks=page.ascii_marks)
    lines = [f"{'waits':<9}" + prefix + title]
    state_line = _state_line(blocker.issue, blocker.facts, blocker.state, page)
    lines.extend(" " * 9 + line for line in cli_view.wrap(state_line, max(page.width - 9, 1)))
    return lines


def _you_rows(issue: BoardIssue, facts: Facts, state: str, page: Page) -> list[str]:
    """The ``you`` row: what is asked in full, then the command; or nothing."""
    if state not in ("partial", "needs you"):
        return _row("you", "nothing is asked of you", page.width)
    attempt = facts.attempts[-1] if facts.attempts else None
    kind = _needs_you_kind(issue, attempt)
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


def _attempt_rows(issue: BoardIssue, facts: Facts, width: int) -> list[str]:
    """The attempt's own rows, from the first attempt on, each with its no-answer words."""
    pr = facts.pr or ("none yet" if not issue.has_open_pr else "unknown")
    rows = (
        ("attempt", _attempt_line(facts)),
        ("used", _used_line(facts)),
        ("cost", _cost_line(facts)),
        *(("phase", text) for text in facts.phases),
        ("branch", facts.branch or "unknown"),
        ("commits", facts.commits or "none yet"),
        ("checks", facts.checks or "not run yet"),
        ("PR", pr),
    )
    return [line for label, text in rows for line in _row(label, text, width)]


def _lost_attempt_line(issue: BoardIssue, since: datetime) -> str:
    """The ``attempt`` row while the log is lost: the board's floor, the rest unknown (CLI-R18).

    An open pull request means at least one attempt ran; the count is never
    read as 0, and who ran it and how it ended only the log knows.
    """
    unknown = cli_view.unknown(since)
    if issue.has_open_pr:
        return f"{cli_view.at_least(1)}; who runs it and how it ended {unknown}"
    return unknown


def _log_lost_rows(shown: Shown) -> list[str]:
    """The rows while the log cannot be read: the board's own, and the log's as unknown.

    The ``ready`` row and the pull request come from the board; each row
    only the log knows reads ``unknown since HH:MM``, never 0 or blank.
    """
    issue, state, page = shown.issue, shown.state, shown.page
    unknown = cli_view.unknown(page.now)
    rows = (
        ("ready", _ready_line(issue)),
        ("attempt", _lost_attempt_line(issue, page.now)),
        ("used", unknown),
        ("cost", unknown),
        ("PR", "open" if issue.has_open_pr else "none yet"),
        ("latest", unknown),
    )
    lines = [line for label, text in rows for line in _row(label, text, page.width)]
    if state in ("partial", "needs you"):
        return lines + _you_rows(issue, shown.facts, state, page)
    return lines + _row("you", unknown, page.width)


def _rows(shown: Shown) -> list[str]:
    """Every row in the order the page fixes, each in the page's words."""
    issue, facts, state, page = shown.issue, shown.facts, shown.state, shown.page
    lines = _row("state", _state_line(issue, facts, state, page), page.width)
    if shown.blocker is not None:
        lines.extend(_waits_rows(shown.blocker, page))
    if facts.engine_hold:
        lines.extend(_row("engine", facts.engine_hold, page.width))
    if shown.log_lost:
        return lines + _log_lost_rows(shown)
    if facts.attempts:
        lines.extend(_attempt_rows(issue, facts, page.width))
    else:
        lines.extend(_row("ready", _ready_line(issue), page.width))
    if state in ("running", "quiet"):
        lines.extend(_row("latest", facts.latest or "unknown", page.width))
    lines.extend(_you_rows(issue, facts, state, page))
    return lines


#: The source ``show`` names when the durable log cannot be read, in the words of ``status``.
_LOG_LOST = "the durable log cannot be read"

#: What the banner says of the rows below it when the log is down.
_LOG_LOST_NOTE = "the rows only the log knows read unknown below; the rest comes from the board"


def _log_lost_head(page: Page) -> list[str]:
    """The log's header lines of CLI-R17 and the degraded banner, as ``status`` shows them."""
    lost = cli_view.Source(
        name="log", state=cli_view.SourceState.UNREACHABLE, since=page.now, reason=_LOG_LOST
    )
    return [
        *cli_view.source_lines(lost, now=page.now),
        *cli_view.degraded_log_banner(note=_LOG_LOST_NOTE),
    ]


def render(shown: Shown) -> list[str]:
    """The whole page: the title, the read line, a blank line, then the rows.

    When the log cannot be read, line 1 carries the alarm of CLI-R9 and the
    read line is followed by the log's header lines and the banner (CLI-R18).
    """
    page = shown.page
    lines = _title_lines(shown.issue, shown.state, page)
    if shown.log_lost:
        lines[0] = dict(cli_view.ALARMS)["log down"] + lines[0]
    lines.extend(cli_view.wrap(cli_view.read_line(page.repo, page.now), page.width))
    if shown.log_lost:
        lines.extend(_log_lost_head(page))
    lines.append("")
    lines.extend(_rows(shown))
    return lines


# --------------------------------------------------------------------------
# The board-owned object of BOARD-R41, for people and for ``--json``
# --------------------------------------------------------------------------


def as_view(obj: dict[str, object]) -> dict[str, object]:
    """The issue object with the read-view format named beside its own schema (P14).

    ``dev-org.issue.v1`` stays the object's own contract (BOARD-R41); the
    ``format`` and ``view`` fields only add what every read view's
    ``--json`` carries, so one reader can tell all four views apart.
    """
    return {"format": cli_view.VIEW_FORMAT, "view": "issue", **obj}


def human_view(number: str, obj: dict[str, object]) -> str:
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


__all__ = ["ATTEMPT_LIMIT", "as_view", "human_view", "render"]
