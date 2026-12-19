"""The ``show`` command's text: gathered facts turned into the page's lines.

Every function here takes the plain data of
:mod:`dev_org.commands.status.show_gather` (an issue, its :class:`Facts` and
the :class:`_Page`) and returns lines or words; nothing reads the board, the
log or GitHub. The words come from :mod:`dev_org.cli_view`, the vocabulary
every view shares, and the state word from the same reading ``status`` makes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import cli_view
from dev_org.commands import status as _status
from dev_org.commands.status.show_gather import ATTEMPT_LIMIT, Facts, _Page
from dev_org.core import board as board_core

if TYPE_CHECKING:
    from dev_org.commands.status.show_gather import Blocker
    from dev_org.core.board import BoardIssue
    from dev_org.state.models import Attempt

#: The words for a need that waits on the operator, per kind.
_NEEDS_YOU_INTRO = {
    "question": "a question waits for you:",
    "split": "a split is proposed; read it, then say yes:",
    "stopped": "the attempt was stopped by you:",
}


# The state: the same reading status makes, in the page's fuller words
# --------------------------------------------------------------------------


def _state_of_gate(issue: BoardIssue) -> str:
    """The state of an issue the log does not know: ready, or what holds it."""
    return "ready" if board_core.eligible(issue) is None else "waiting"


def _state_of_attempt(issue: BoardIssue, attempt: Attempt, facts: Facts, page: _Page) -> str:
    """The state of an issue the log knows: its newest attempt's course."""
    if attempt.status == "running":
        last_sign = cli_view.local(facts.last_sign) if facts.last_sign else None
        quiet = last_sign is not None and page.now - last_sign >= cli_view.QUIET_AFTER
        return "quiet" if quiet else "running"
    if attempt.status == "failed":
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


def _waits_rows(waits: Blocker, page: _Page) -> list[str]:
    """The ``waits`` row: what it waits for, the issue shown as its own two lines."""
    blocker = waits.issue
    if blocker is None:
        return _row("waits", f"#{waits.number}", page.width)
    blocker_facts = waits.facts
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


def _rows(issue: BoardIssue, facts: Facts, page: _Page, waits: Blocker | None = None) -> list[str]:
    """Every row in the order the page fixes, each in the page's words.

    ``waits`` is the gathered issue it waits for; the row shows only while
    the state is ``waiting``.
    """
    state = _state_of(issue, facts, page)
    lines = _row("state", _state_line(issue, facts, state, page), page.width)
    if state == "waiting" and waits is not None:
        lines.extend(_waits_rows(waits, page))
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


def _as_view(obj: dict[str, object]) -> dict[str, object]:
    """The issue object with the read-view format named beside its own schema (P14).

    ``dev-org.issue.v1`` stays the object's own contract (BOARD-R41); the
    ``format`` and ``view`` fields only add what every read view's
    ``--json`` carries, so one reader can tell all four views apart.
    """
    return {"format": cli_view.VIEW_FORMAT, "view": "issue", **obj}


def render_rows(issue: BoardIssue, facts: Facts, page: _Page, waits: Blocker | None = None) -> list[str]:
    """The page's rows under its two header lines, drawn from gathered data alone."""
    return _rows(issue, facts, page, waits)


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
