"""How the overview is drawn: its lines for a person, its document for a script.

Everything here reads the view model :mod:`dev_org.commands.status.gather`
builds and turns it into the screen's two lines per issue (CLI-R10-CLI-R13)
or into one ``dev-org.view.v1`` document (P14). Nothing here reads the board;
the running lines ask the gathering for a lane's facts through the module,
so a test that holds the gathering's seams holds these lines too.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import cli_view, service
from dev_org.commands import health as _health
from dev_org.commands.status import gather
from dev_org.core import board as board_core
from dev_org.core import flow_rate, loop_handover

if TYPE_CHECKING:
    from datetime import datetime

    from dev_org.commands.status.gather import Entry, Overview, _View
    from dev_org.core.board import BoardIssue
    from dev_org.state.models import Attempt

#: A block shows at most this many issues, then ``  and N more``; NEEDS YOU
#: is never shortened (CLI-R11).
MAX_SHOWN = 5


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
    title = cli_view.cut(issue.title, max(width - 4, 1), ascii_marks=ascii_marks)
    return f"{mark} #{issue.external_id} {title}"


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
        return "needs you: partial, must be split"
    if kind == "question":
        return "needs you: a question waits"
    if kind == "stopped":
        return "needs you: stopped"
    return "needs you"


def _where_suffix(  # noqa: PLR0913 - the running facts (lane, agent, node, model, pr) are one line two
    *,
    state: str,
    lane: str | None,
    agent: str | None,
    node: str | None,
    model: str | None,
    pr: str | None,
) -> str:
    """The ``  on lane a · agent · node · model · PR`` tail of a running line (t-GH-607).

    Named only for the states that are actually running (never quiet/…), so the
    operator sees who is doing what and where at a glance. Each fact appears
    only when the log journals it.
    """
    if state != "running":
        return ""
    bits: list[str] = []
    if lane:
        bits.append(f"lane {lane}")
    if agent:
        bits.append(agent)
    if node:
        bits.append(node)
    if model:
        bits.append(model)
    if pr:
        bits.append(f"PR #{pr}")
    return ("  " + " · ".join(bits)) if bits else ""


def _in_flight_line(  # noqa: PLR0913 - the running facts (lane, agent, node, model, pr) are one line two
    attempt: Attempt | None,
    state: str,
    *,
    now: datetime,
    lane: str | None = None,
    agent: str | None = None,
    node: str | None = None,
    model: str | None = None,
    pr: str | None = None,
) -> str:
    """Line two of an issue the log knows: running, quiet, checking, failed, done."""
    budget = cli_view.limit(gather.ATTEMPT_BUDGET.total_seconds())
    started = attempt.started_at if attempt is not None else None
    elapsed = cli_view.duration((now - cli_view.local(started)).total_seconds()) if started else ""
    ended = attempt.ended_at if attempt is not None else None
    where = _where_suffix(state=state, lane=lane, agent=agent, node=node, model=model, pr=pr)
    if state == "running":
        return f"running {elapsed} of {budget}{where}"
    if state == "quiet":
        return f"quiet, running {elapsed} of {budget}"
    if state == "checking":
        waited = cli_view.age((now - cli_view.local(ended)).total_seconds()) if ended else ""
        return f"checking{(' ' + waited) if waited else ''}: pull request open"
    if state == "failed":
        return "failed"
    when = f": {cli_view.clock(ended)}" if ended else ""
    return f"done{when}"


def _gate_line(issue: BoardIssue, state: str, *, picked: str | None) -> str:
    """Line two of an issue the log does not know: ready, or what holds it."""
    if state == "ready":
        band = f", priority {board_core.priority_of(issue)}" if gather._has_priority(issue) else ""
        if picked == issue.external_id:
            return f"ready{band}, next to be picked"
        return f"ready{band}"
    blockers = board_core.open_dependencies(issue)
    if blockers:
        return f"waiting for #{min(blockers, key=int)}"
    if board_core.READY_LABEL not in issue.labels:
        return "waiting to be marked ready"
    return "waiting for its list of files"


def _state_line(issue: BoardIssue, attempt: Attempt | None, state: str, view: _View) -> str:
    """Line two: the state word, then the fact that matters (CLI-R10)."""
    if state in ("checking", "failed", "done"):
        return _in_flight_line(attempt, state, now=view.now)
    if state == "stale":
        return "stale session: not a running lane, left by a restart"
    if state == "died":
        return service.DIED_NO_ENDING
    if state in ("running", "quiet"):
        _live, lane, agent, node, model, pr = gather._lane_facts(view.store, attempt)
        return _in_flight_line(
            attempt, state, now=view.now, lane=lane, agent=agent, node=node, model=model, pr=pr
        )
    return _gate_line(issue, state, picked=view.picked)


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
    for issue, attempt, state in shown:
        lines.append(_issue_line(issue, state, view.width, ascii_marks=view.ascii_marks))
        if needs_you:
            lines.append(f"  {_needs_you_fact(state)}")
            lines.extend(f"  {command}" for command in _needs_you_commands(issue, state))
        else:
            lines.append(f"  {_state_line(issue, attempt, state, view)}")
    if not needs_you and len(entries) > MAX_SHOWN:
        lines.append(f"  and {len(entries) - MAX_SHOWN} more")
    return lines


def overview_lines(overview: Overview) -> list[str]:
    """The overview as a person reads it, drawn from the view model."""
    now, blocks, view = overview.now, overview.blocks, overview.view
    needs = len(blocks["needs_you"])
    complete = overview.board_ok and overview.log_ok
    lines = [cli_view.alarm(needs, loop=overview.loop, sources=overview.sources, complete=complete, now=now)]
    lines.append(cli_view.read_line(overview.repo, now))
    lines.extend([*cli_view.header(overview.loop, overview.sources, now=now), *loop_handover.status_lines()])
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
    lines.extend(_block("RUNNING", f"{len(blocks['running'])} of {gather.AT_ONCE}", blocks["running"], view))
    lines.extend(_block("CHECKING", str(len(blocks["checking"])), blocks["checking"], view))
    ready, waiting = overview.ready, overview.waiting
    lines.extend(_block("NEXT", f"{len(ready)} ready, {len(waiting)} waiting", blocks["next"], view))
    counts = f"{today_merged} merged, {today_failed} failed, {today_partial} partial"
    lines.extend(_block("TODAY", counts, blocks["today"], view))
    lines.extend([*flow_rate.status_lines(service.CONFIG_DIR / "follow.jsonl", overview.now), ""])
    lines.extend(needs_you_lines(overview))

    # The most recent refused delivery, read from the same trace the health
    # view reads (t-GH-615): after a quiet night the operator sees the cause
    # and the exact next step, not a vanished log line.
    lines.extend(_refusal_lines(view, records=overview.trace_records))
    return lines


def needs_you_lines(overview: Overview) -> list[str]:
    """The NEEDS YOU block alone: what waits on the operator, each with its command."""
    entries = overview.blocks["needs_you"]
    return _block("NEEDS YOU", str(len(entries)), entries, overview.view, needs_you=True)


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
    lines.append(f"   next: {refusal.next}")
    return lines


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
        _live, lane, agent, node, model, pr = gather._lane_facts(overview.view.store, attempt)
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
            "running": {"at_once": gather.AT_ONCE, "items": items("running")},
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
        "flow": flow_rate.status_document(service.CONFIG_DIR / "follow.jsonl", overview.now),
    }
    return cli_view.view_document("status", read_at=overview.now, body=body)
