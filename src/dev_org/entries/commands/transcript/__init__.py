"""The ``transcript`` command: what the engine said and did (CLI-R23).

``transcript`` prints the newest five entries of the newest attempt,
oldest first, under a header that says whose account it is: the engine's
own. It never shows a password, token, key or connection string —
``[REDACTED]`` stands in its place — never the value of an environment
variable, the content of a file, or another project's transcript: the
read is scoped to the one engine session the issue's own attempt
recorded, and every text passes the strict redactor before it is shown.

``--all`` prints every entry of the attempt and adds the engine's
private reasoning, which the header's count leaves out. ``--attempt <n>``
reads attempt ``n`` instead of the newest.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from dev_org.entries.cli import cli_shell, cli_view, durable_store
from dev_org.entries.commands.status import show_gather as _show
from dev_org.entries.commands.status import show_render
from dev_org.entries.commands.transcript import transcript_journal
from dev_org.foundation.support.redaction import redact_strict
from dev_org.service.delivery import session_history_wiring, steer

if TYPE_CHECKING:
    import argparse

    from dev_org.foundation.state.models import Attempt
    from dev_org.model.board.board import BoardIssue
    from dev_org.service.delivery.session_history_wiring import Entry

#: The repository the command reads, as ``status`` and ``next`` name it.
REPO = "roykollensvendsen/dev-org"

#: How many entries the view shows of an attempt (CLI-R23).
SHOWN = 5

#: The entry kinds the header's count leaves out: the engine's private
#: reasoning, shown only with ``--all``.
HIDDEN_KINDS = frozenset({"thinks"})


# --------------------------------------------------------------------------
# The seams: the board, the log, the engine's store, the clock. A test
# replaces each, so the view reads them the same way in production and in
# a test.
# --------------------------------------------------------------------------


def _now() -> datetime:
    """The moment the view is read, in local time."""
    return datetime.now().astimezone()


def _issue(repo: str, number: str) -> BoardIssue | None:
    """One issue as the selector sees it, or None when the board knows none.

    The one reader ``show`` uses: a failed read is never reported as an
    absent issue (CLI-R8).
    """
    return _show._issue(repo, number)


def _store() -> _show.IssueRecords | None:
    """The durable log, read-only, or None when it cannot be reached."""
    try:
        return durable_store.open_store(read_only=True)
    except Exception:  # noqa: BLE001 - any failure here is one answer: no log facts
        return None


def _attempts_of(store: _show.IssueRecords | None, number: str) -> list[Attempt]:
    """The issue's attempts, oldest first, as the durable log holds them."""
    if store is None:
        return []
    task = _show._task_of(store, number)
    if task is None:
        return []
    return sorted(store.attempts_for_task(task.id), key=lambda attempt: attempt.started_at)


def _session_of(store: _show.IssueRecords | None, number: str, attempt: Attempt) -> str | None:
    """The engine session the issue's own attempt recorded, or None.

    The session id comes from the attempt's own ``session.started`` event
    (the authoritative task -> session mapping), never from a guess: the
    read is scoped to this one session, so no other project's transcript
    can appear (CLI-R23).
    """
    if store is None:
        return None
    task = _show._task_of(store, number)
    if task is not None:
        try:
            record = steer._session_record_for_task(task.id, attempt.id)
        except cli_shell.CliError:
            # An unreadable log leaves the attempt's own recorded session to fall back on.
            record = None
        if record and record.get("session_id"):
            return str(record["session_id"])
    return attempt.engine_session_id


def _chosen_session(
    store: _show.IssueRecords | None,
    number: str,
    attempts: list[Attempt],
    journal: list[str | None],
    chosen: int,
) -> str | None:
    """The chosen attempt's engine session: the stored attempt's, else its start record's.

    The start record in the journal names the engine's own session (DEL-R44),
    so the session is found even when no attempt is stored.
    """
    if attempts:
        stored = _session_of(store, number, attempts[chosen - 1])
        if stored:
            return stored
    return journal[chosen - 1] if chosen <= len(journal) else None


def _entries(session_id: str) -> list[Entry]:
    """The engine's account of the session, as entries, oldest first.

    The mapping lives with the engine surface that reads the store
    (ADR-DEV-015): user messages are ``asked`` and ``you``, assistant
    text ``says``, reasoning ``thinks`` and tool calls ``does``, each cut
    to one line that names what the tool touched and never its content.
    """
    store = session_history_wiring.opencode_session_store()
    return session_history_wiring.transcript_entries(store, session_id)


# --------------------------------------------------------------------------
# The view
# --------------------------------------------------------------------------


def _pick_attempt(count: int, typed: str | None, number: str) -> int:
    """The 1-based number of the attempt to read, of ``count``: the typed one, or the newest."""
    if not typed:
        return count
    try:
        chosen = int(str(typed))
    except ValueError:
        raise cli_shell.usage(
            f'"{typed}" is not an attempt number',
            why="an attempt is typed as its number",
            next_step=f"dev-org transcript {number} --help",
        ) from None
    if chosen < 1 or chosen > count:
        raise cli_shell.wrong_state(
            f"#{number} has no attempt {chosen}",
            why=f"#{number} has {count} attempt{'s' if count != 1 else ''}",
            next_step=f"dev-org transcript {number}",
        )
    return chosen


def _entry_lines(entry: Entry, width: int) -> list[str]:
    """One entry as the page shows it: time, kind, text, wrapped under it."""
    text = redact_strict(entry.text)
    when = cli_view.clock(entry.at) if entry.at is not None else "--:--"
    head = f"{when} {entry.kind}  "
    wrapped = cli_view.wrap(text, max(width - len(head), 1))
    lines = [head + wrapped[0]]
    lines.extend(" " * len(head) + line for line in wrapped[1:])
    return lines


def _header_lines(issue: BoardIssue, attempts: list[Attempt], number: int, page: _show.Page) -> list[str]:
    """The issue, the read line, and the header that says whose account it is."""
    facts = _show.Facts(attempts=tuple(attempts))
    state = _show._state_of(issue, facts, page)
    lines = show_render._title_lines(issue, state, page)
    lines.extend(cli_view.wrap(cli_view.read_line(REPO, page.now), page.width))
    lines.append(f"attempt {number}, as the engine tells it")
    return lines


def _shown(entries: list[Entry], number: str, *, show_all: bool) -> tuple[list[Entry], list[str]]:
    """The entries to show, and the lines that tell how many were left out."""
    if show_all:
        return entries, []
    visible = [entry for entry in entries if entry.kind not in HIDDEN_KINDS]
    shown = visible[-SHOWN:]
    return shown, [
        f"the last {len(shown)} of {len(visible)} entries; for all of them:",
        f"  dev-org transcript {number} --all",
    ]


# --------------------------------------------------------------------------
# The command
# --------------------------------------------------------------------------


def transcript(args: argparse.Namespace) -> int:
    """What the engine said and did on one issue's attempt (CLI-R23).

    ``dev-org transcript <issue>`` prints the newest five entries of the
    newest attempt, oldest first, under a header that says the account is
    the engine's own; every secret stands as ``[REDACTED]``. ``--all``
    prints every entry and adds the engine's private reasoning. An issue
    with no attempt, or an attempt with no session, is a true "there is
    nothing": a line on stdout with exit 0.
    """
    number = str(cli_shell.issue_arg(getattr(args, "issue", None), command="transcript"))
    issue = _issue(REPO, number)
    if issue is None:
        raise cli_shell.no_such_issue(
            f"{REPO} has no issue #{number}",
            why="GitHub knows no issue with that number",
            next_step="dev-org status",
        )
    store = _store()
    attempts = _attempts_of(store, number)
    journal = transcript_journal.started_sessions(int(number))
    count = len(attempts) or len(journal)
    if not count:
        cli_shell.result(f"no transcript for #{number}: no attempt has started")
        return 0

    chosen = _pick_attempt(count, getattr(args, "attempt_number", None), number)
    session_id = _chosen_session(store, number, attempts, journal, chosen)
    if not session_id:
        cli_shell.result(f"no transcript for #{number}: the attempt has no engine session")
        return 0

    entries = _entries(session_id)
    if not entries:
        cli_shell.result(f"no transcript for #{number}: the attempt's session holds no entries")
        return 0

    page = _show.Page(
        now=_now(),
        width=cli_view.view_width(narrow=bool(getattr(args, "narrow", False))),
        ascii_marks=cli_view.ascii_marks(),
    )
    show_all = bool(getattr(args, "all", False))
    shown, telling = _shown(entries, number, show_all=show_all)
    lines = _header_lines(issue, attempts, chosen, page)
    lines.extend(telling)
    lines.append("")
    for entry in shown:
        lines.extend(_entry_lines(entry, page.width))

    for line in lines:
        cli_shell.result(line)
    return 0


__all__ = ["transcript"]
