"""How the ``status`` overview is drawn: lines for a person, a document for a script.

Everything here turns the view model that
:mod:`dev_org.entries.commands.status.gather` read into text and a
``dev-org.view.v1`` document. It reads no board, log or file itself: what it
needs beyond the model it asks the model for.
"""

from __future__ import annotations

import textwrap
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from dev_org.core.board.issues import status_door
from dev_org.core.board.store import backlog_agreement
from dev_org.core.observe.views.views.needs import (
    loop_need,
    merged_stalls,
    open_needs,
    refusal_lines,
    short_disk_lines,
    spell_count_words,
    spell_need_line,
    stall_count_words,
    stall_need_line,
)
from dev_org.entries.cli import cli_view
from dev_org.entries.commands.status import health_gather as _health
from dev_org.entries.commands.status.dead_drafts import dead_draft_lines
from dev_org.entries.commands.status.gather import AT_ONCE, ATTEMPT_BUDGET, MAX_SHOWN, Entry, Overview, _View
from dev_org.entries.commands.status.main_checks_line import main_checks_lines
from dev_org.model.names.labels import READY_LABEL
from dev_org.service import settings
from dev_org.service.delivery.attempts.settle import DIED_NO_ENDING

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.board.issues.status_door import BoardIssue
    from dev_org.core.observe.views.views.needs import LoopNeed
    from dev_org.foundation.state.models import Attempt


def _has_priority(issue: BoardIssue) -> bool:
    """Whether the issue carries a ``prio:N`` label; absent priority comes last."""
    return any(label.startswith("prio:") for label in issue.labels)


# --------------------------------------------------------------------------
# The lines: two per issue, a command on its own line
# --------------------------------------------------------------------------


def _mark_of(state: str) -> str:
    """The mark one block state wears: its own word, or the needs-you mark."""
    if state == "split":
        return "partial"
    if state in ("question", "stopped"):
        return "needs you"
    if state == "stale":
        return "waiting"
    if state == "died":
        return "failed"
    return state


def _issue_line(issue: BoardIssue, state: str, width: int, *, ascii_marks: bool) -> str:
    """Line one: the mark, the number and the title (CLI-R10)."""
    mark = cli_view.mark(_mark_of(state), ascii_marks=ascii_marks)
    prefix = f"{mark} #{issue.external_id} "
    title = cli_view.cut(issue.title, max(width - cli_view.display_width(prefix), 1), ascii_marks=ascii_marks)
    return f"{prefix}{title}"


def _needs_you_commands(issue: BoardIssue, kind: str) -> list[str]:
    """The commands that answer one needs-you item (CLI-R12).

    A split ends with two commands: ``show``, because the proposal must be
    read before the yes, then ``approve``.
    """
    number = issue.external_id
    if kind == "split":
        return [f"dev-org show {number}", f"dev-org approve {number}"]
    if kind == "question":
        return [f'dev-org answer {number} "<your answer>"']
    if kind == "stopped":
        return [f"dev-org deliver {number}"]
    return [f"dev-org show {number}"]


def _needs_you_fact(kind: str) -> str:
    """Line two of a needs-you item: the state word, then what is asked."""
    if kind == "split":
        return "partial: must be split"
    if kind == "question":
        return "needs you: a question waits"
    if kind == "stopped":
        return "needs you: stopped"
    return "needs you"


@dataclass(frozen=True)
class RunningFacts:
    """Where a running delivery runs: its lane, agent, node, model and pull request.

    The five facts always travel together from the log to line two, so they
    are one record; each is None when the log does not journal it.
    """

    lane: str | None = None
    agent: str | None = None
    node: str | None = None
    model: str | None = None
    pr: str | None = None

    def bits(self) -> list[str]:
        """The facts the log journals, each worded as the running line shows it."""
        worded = (
            f"lane {self.lane}" if self.lane else None,
            self.agent,
            self.node,
            self.model,
            f"PR #{self.pr}" if self.pr else None,
        )
        return [bit for bit in worded if bit]


#: No running facts: the line of a state that names no lane.
NO_FACTS = RunningFacts()


def _where_suffix(*, state: str, facts: RunningFacts) -> str:
    """The ``  on lane a · agent · node · model · PR`` tail of a running line (t-GH-607).

    Named only for the states that are actually running (never quiet/…), so the
    operator sees who is doing what and where at a glance. Each fact appears
    only when the log journals it.
    """
    bits = facts.bits() if state == "running" else []
    return ("  " + " · ".join(bits)) if bits else ""


def _elapsed(attempt: Attempt | None, now: datetime) -> str:
    """How long the attempt has run, or nothing when its start is unknown."""
    started = attempt.started_at if attempt is not None else None
    return cli_view.duration((now - cli_view.local(started)).total_seconds()) if started else ""


def _ended(attempt: Attempt | None) -> datetime | None:
    """When the attempt ended, or None when it has not or is unknown."""
    return attempt.ended_at if attempt is not None else None


def _budget() -> str:
    """The time one attempt may run, as the line words it."""
    return cli_view.limit(ATTEMPT_BUDGET.total_seconds())


def _running_line(attempt: Attempt | None, now: datetime, facts: RunningFacts) -> str:
    where = _where_suffix(state="running", facts=facts)
    return f"running {_elapsed(attempt, now)} of {_budget()}{where}"


def _quiet_line(attempt: Attempt | None, now: datetime, _facts: RunningFacts) -> str:
    return f"quiet, running {_elapsed(attempt, now)} of {_budget()}"


def _checking_line(attempt: Attempt | None, now: datetime, _facts: RunningFacts) -> str:
    ended = _ended(attempt)
    waited = cli_view.age((now - cli_view.local(ended)).total_seconds()) if ended else ""
    return f"checking{(' ' + waited) if waited else ''}: pull request open"


def _failed_line(_attempt: Attempt | None, _now: datetime, _facts: RunningFacts) -> str:
    return "failed"


def _done_line(attempt: Attempt | None, _now: datetime, _facts: RunningFacts) -> str:
    ended = _ended(attempt)
    when = f": {cli_view.clock(ended)}" if ended else ""
    return f"done{when}"


#: Each state word's own writer of line two; any other state reads as done.
_STATE_LINES: dict[str, Callable[[Attempt | None, datetime, RunningFacts], str]] = {
    "running": _running_line,
    "quiet": _quiet_line,
    "checking": _checking_line,
    "failed": _failed_line,
    "done": _done_line,
}


def _in_flight_line(
    attempt: Attempt | None,
    state: str,
    *,
    now: datetime,
    facts: RunningFacts = NO_FACTS,
    **loose: str | None,
) -> str:
    """Line two of an issue the log knows: running, quiet, checking, failed, done.

    The running facts come as one record; ``loose`` still takes them one by
    one by name (``lane=``, ``agent=``, ...) for a caller that has no record.
    """
    record = RunningFacts(**loose) if loose else facts
    return _STATE_LINES.get(state, _done_line)(attempt, now, record)


def _gate_line(issue: BoardIssue, state: str, *, picked: str | None) -> str:
    """Line two of an issue the log does not know: ready, or what holds it."""
    if state == "ready":
        band = f", priority {status_door.priority_of(issue)}" if _has_priority(issue) else ""
        if picked == issue.external_id:
            return f"ready{band}, next to be picked"
        return f"ready{band}"
    blockers = status_door.open_dependencies(issue)
    if blockers:
        return f"waiting for #{min(blockers, key=int)}"
    if READY_LABEL not in issue.labels:
        return "waiting to be marked ready"
    return "waiting for its list of files"


def _state_line(issue: BoardIssue, attempt: Attempt | None, state: str, view: _View) -> str:
    """Line two: the state word, then the fact that matters (CLI-R10)."""
    if state in ("checking", "failed", "done"):
        return _in_flight_line(attempt, state, now=view.now)
    if state == "stale":
        return "waiting: a stale session, not a running lane, left by a restart"
    if state == "died":
        return f"failed: {DIED_NO_ENDING}"
    if state in ("running", "quiet"):
        _live, lane, agent, node, model, pr = view.lane_facts(attempt)
        facts = RunningFacts(lane=lane, agent=agent, node=node, model=model, pr=pr)
        return _in_flight_line(attempt, state, now=view.now, facts=facts)
    return _gate_line(issue, state, picked=view.picked)


def entry_lines(entry: Entry, view: _View, *, needs_you: bool = False) -> list[str]:
    """One issue as its block draws it: the mark line, then the line that starts with its word (CLI-R15).

    In NEEDS YOU the word line is what is asked, and the commands that answer it follow.
    """
    issue, attempt, state = entry
    lines = [_issue_line(issue, state, view.width, ascii_marks=view.ascii_marks)]
    if not needs_you:
        return [*lines, f"  {_state_line(issue, attempt, state, view)}"]
    lines.append(f"  {_needs_you_fact(state)}")
    return [*lines, *(f"  {command}" for command in _needs_you_commands(issue, state))]


def _block(
    name: str,
    count_text: str,
    entries: list[Entry],
    view: _View,
    *,
    needs_you: bool = False,
) -> list[str]:
    """One block: its header with the count, then the issues.

    NEEDS YOU is never shortened and each item ends with the command that
    answers it, alone on its line after two spaces (CLI-R12, CLI-R13).
    """
    lines = [f"{name} {count_text}"]
    shown = entries if needs_you else entries[:MAX_SHOWN]
    for entry in shown:
        lines.extend(entry_lines(entry, view, needs_you=needs_you))
    if not needs_you and len(entries) > MAX_SHOWN:
        lines.append(f"  and {len(entries) - MAX_SHOWN} more")
    return lines


def _agreement(overview: Overview) -> backlog_agreement.Agreement:
    """How many days the backlog copy has matched GitHub, read from the trace (issue #4296).

    Read from the trace file itself, as the FLOW row is, so the document form
    (which reads no trace records) carries the same run as the text form.
    """
    return backlog_agreement.agreement_from_trace(settings.CONFIG_DIR / "follow.jsonl", overview.now)


def overview_lines(overview: Overview) -> list[str]:
    """The overview as a person reads it, drawn from the view model."""
    now, blocks, view = overview.now, overview.blocks, overview.view
    # An idle spell counts only when its blocker waits on the owner's decision (BOX-R4).
    stalls, spells = _open_needs(overview)
    paused = loop_need(overview.trace_records)  # the provider refused, and only the owner can act (DEL-R20)
    provider = [] if paused else refusal_lines(overview.trace_records)  # a refusal that ends by itself
    short = short_disk_lines(overview.trace_records)  # a full disk pauses the loop (DEL-R50)
    owed = len(stalls) + len(spells) + (1 if paused or provider else 0) + len(short)
    needs = len(blocks["needs_you"]) + owed
    complete = overview.board_ok and overview.log_ok
    lines = [cli_view.alarm(needs, loop=overview.loop, sources=overview.sources, complete=complete, now=now)]
    lines.append(cli_view.read_line(overview.repo, now))
    # A loop item in NEEDS YOU already ends on ``dev-org start``, so the header leaves it out (CLI-R17).
    header = cli_view.header(overview.loop, overview.sources, now=now, command=paused is None)
    lines.extend([*header, *overview.loop_lines()])
    if not overview.log_ok:
        # The durable log cannot be read, so the delivery facts below are from
        # the sources that could answer, never the live log. The alarm on line
        # 1 already names it loudly; this banner names the cause and the check
        # command, in the same shape every degraded view uses (t-GH-614).
        lines.extend(
            cli_view.degraded_log_banner(
                note="the delivery rows below are what the other sources could say, not the live log"
            )
        )
    today_merged, today_failed, today_partial = overview.today_counts()
    lines.append("")
    lines.extend(_block("RUNNING", f"{len(blocks['running'])} of {AT_ONCE}", blocks["running"], view))
    lines.extend(_block("CHECKING", str(len(blocks["checking"])), blocks["checking"], view))
    ready, waiting = overview.ready, overview.waiting
    lines.extend(_block("NEXT", f"{len(ready)} ready, {len(waiting)} waiting", blocks["next"], view))
    lines.extend(ready_fault_lines(overview.ready_faults))
    lines.extend(dead_draft_lines(overview.trace_records, now))  # a repair the merge pass made (issue #6120)
    lines.extend(main_checks_lines(overview.trace_records, now))  # main judged by an old run (issue #6955)
    counts = f"{today_merged} merged, {today_failed} failed, {today_partial} partial"
    lines.extend(_block("TODAY", counts, blocks["today"], view))
    lines.extend([*overview.flow_lines(), backlog_agreement.agreement_line(_agreement(overview)), ""])
    lines.extend(_block("NEEDS YOU", str(needs), blocks["needs_you"], view, needs_you=True))
    lines.extend(f"  {line}" for line in [*provider, *short])
    lines.extend(_stall_lines(stalls))
    lines.extend(_spell_lines(spells))

    # The most recent refused delivery, read from the same trace the health
    # view reads (t-GH-615): after a quiet night the operator sees the cause
    # and the exact next step, not a vanished log line.
    lines.extend(_refusal_lines(view, records=overview.trace_records))
    if paused:  # last of all: nothing else starts until it is answered (CLI-R12)
        lines.extend(_loop_item_lines(paused, view))
    return lines


def _loop_item_lines(paused: LoopNeed, view: _View) -> list[str]:
    """The ``loop`` item: what the provider refused, what to do, and its command alone (CLI-R12, CLI-R13)."""
    title = cli_view.cut(paused.title, max(view.width - 7, 1), ascii_marks=view.ascii_marks)
    lines = [f"{cli_view.mark('needs you', ascii_marks=view.ascii_marks)} loop {title}"]
    for words in (f"needs you: paused{_paused_age(paused, view.now)}", paused.refused, paused.fix):
        lines.extend(
            textwrap.wrap(
                words, view.width, initial_indent="  ", subsequent_indent="  ", break_on_hyphens=False
            )
        )
    return [*lines, f"  {paused.command}"]


def _paused_age(paused: LoopNeed, now: datetime) -> str:
    """How long the loop has been paused, after a space; nothing when the trace names no time."""
    try:
        since = datetime.fromisoformat(paused.paused_at)
    except ValueError:
        return ""
    return f" {cli_view.age((now - cli_view.local(since)).total_seconds())}"


#: The widest line the faults of ready issues may take (issue #5701).
FAULT_WIDTH = 80


def ready_fault_lines(findings: list[status_door.ReadyFault]) -> list[str]:
    """The ready issues whose text has a fault, one line each; nothing when there is none (issue #5701)."""
    if not findings:
        return []
    lines = [f"READY WITH A FAULT {len(findings)}"]
    lines.extend(f"  #{finding.number} {finding.words}"[:FAULT_WIDTH] for finding in findings)
    return lines


def needs_you_lines(overview: Overview) -> list[str]:
    """The NEEDS YOU block alone: what waits on the operator, each with its command."""
    entries = overview.blocks["needs_you"]
    return _block("NEEDS YOU", str(len(entries)), entries, overview.view, needs_you=True)


def stall_needs_lines(overview: Overview) -> list[str]:
    """The open stalls in the needs block: their count first, then one line each (issue #4814).

    A stall dev-org relieved itself, or one whose rule cleared, has left the trace's
    open stalls already, so only those whose relief waits on the owner remain.
    """
    return _stall_lines(_open_needs(overview)[0])


def _open_needs(overview: Overview) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """The open stalls and the idle spells on the owner, from one pass over the trace.

    The stalls are the trace's, then those only the stall watch's memory holds.
    ``dev-org needs`` and the terminal view join the same two sources, so every
    surface lists the same stalls and spells (BOX-R5, issue #5549, issue #6796).
    """
    from_trace, spells = open_needs(overview.trace_records, overview.now)
    return merged_stalls(from_trace, overview.remembered_stalls()), spells


#: The widest line the overview prints (issue #5267).
MAX_COLUMNS = 80


def _within(line: str) -> str:
    """The line cut to ``MAX_COLUMNS``, ending in ``...`` when it had to be cut."""
    return line if len(line) <= MAX_COLUMNS else line[: MAX_COLUMNS - 3] + "..."


def _stall_lines(stalls: list[dict[str, object]]) -> list[str]:
    """The count of open stalls, then each one's subject, rule and age on one line."""
    if not stalls:
        return []
    rows = [f"  {stall_need_line(s)}" for s in stalls]
    return [f"  {stall_count_words(len(stalls))}", *(_within(row) for row in rows)]


def _spell_lines(spells: list[dict[str, object]]) -> list[str]:
    """The count of idle spells on the owner, then each one's blocker, waiting issues and age."""
    if not spells:
        return []
    rows = [f"  {spell_need_line(s)}" for s in spells]
    return [f"  {spell_count_words(len(spells))}", *(_within(row) for row in rows)]


# --------------------------------------------------------------------------
# The machine form: the same view model as one dev-org.view.v1 document
# --------------------------------------------------------------------------


def entry_document(entry: Entry, overview: Overview) -> dict[str, object]:
    """One issue of a block as the document names it."""
    issue, attempt, state = entry
    item: dict[str, object] = {
        "issue": int(issue.external_id),
        "title": issue.title,
        "state": _mark_of(state),
        "detail": state,
        "started_at": cli_view.moment_iso(attempt.started_at if attempt is not None else None),
    }
    if state in ("question", "stopped", "split"):
        item["asks"] = _needs_you_fact(state)
        item["commands"] = _needs_you_commands(issue, state)
    if state in ("running", "quiet"):
        _live, lane, agent, node, model, pr = overview.view.lane_facts(attempt)
        item["where"] = {"lane": lane, "agent": agent, "node": node, "model": model, "pr": pr}
    return item


def needs_body(overview: Overview) -> dict[str, object]:
    """The facts of the needs view: every item that waits on the operator."""
    items = [entry_document(entry, overview) for entry in overview.blocks["needs_you"]]
    return {"count": len(items), "complete": overview.board_ok and overview.log_ok, "items": items}


def overview_document(overview: Overview) -> dict[str, object]:
    """The overview as one ``dev-org.view.v1`` document (P14)."""
    blocks = overview.blocks
    today_merged, today_failed, today_partial = overview.today_counts()

    def items(name: str) -> list[dict[str, object]]:
        return [entry_document(entry, overview) for entry in blocks[name]]

    body: dict[str, object] = {
        "project": overview.repo,
        "loop": {
            "state": overview.loop.state,
            "at": cli_view.moment_iso(overview.loop.at),
            "cause": overview.loop.cause,
        },
        "sources": [cli_view.source_document(source, now=overview.now) for source in overview.sources],
        "blocks": {
            "running": {"at_once": AT_ONCE, "items": items("running")},
            "checking": {"items": items("checking")},
            "next": {
                "ready": len(overview.ready),
                "waiting": len(overview.waiting),
                "picked": int(overview.picked) if overview.picked else None,
                "items": items("next"),
            },
            "today": {
                "merged": today_merged,
                "failed": today_failed,
                "partial": today_partial,
                "items": items("today"),
            },
        },
        "needs_you": needs_body(overview),
        "flow": overview.flow_document(),
        "backlog_agreement": backlog_agreement.agreement_document(_agreement(overview)),
        "ready_faults": [finding.document() for finding in overview.ready_faults],
    }
    return cli_view.view_document("status", read_at=overview.now, body=body)


def _refusal_lines(view: _View, *, records: list[dict[str, object]]) -> list[str]:
    """The most recent refused delivery's lines, its next step included.

    Reuses the health view's reader (t-GH-615): the newest ``loop.failed``
    that carries the full diagnosis (``error``, ``why``, ``next``) renders
    as the cause and the command or edit that fixes it, so an operator who
    runs ``dev-org status`` after a quiet night is not left with a vanished
    log line. Returns no lines when there is no recent refusal to surface.
    """
    refusal = _health.last_refusal(records, now=view.now)
    if refusal is None:
        return []
    who = f"#{refusal.external_id.removeprefix('GH-')}" if refusal.external_id else "board"
    lines = [f"refused  {who}: {refusal.error}"]
    if refusal.why:
        lines.append(f"   why:  {refusal.why}")
    return [*lines, *_next_step_lines(refusal.next)]


def _next_step_lines(step: str) -> list[str]:
    """A refusal's next step: its words on the ``next:`` line, then its command alone (CLI-R13).

    ``dev-org deliver 13`` reads ``next: run:`` with the command on the line
    after, two spaces in, so it is copied whole; a step with no command stays
    on its one line.
    """
    at = step.find("dev-org ")
    if at < 0:
        return [f"   next: {step}"]
    words = step[:at].rstrip(" :") or "run"
    return [f"   next: {words}:", f"  {step[at:]}"]
