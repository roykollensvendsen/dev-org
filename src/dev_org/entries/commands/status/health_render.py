"""The health screen's drawing: the facts the gather part read, as lines of text.

Nothing here reads the board, the trace or the process table; every function
takes the facts it draws. The marks and colours come from
:mod:`dev_org.entries.cli.cli_view`, the vocabulary every view shares (CLI-R14-CLI-R20).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from dev_org.entries.cli import cli_view
from dev_org.entries.commands.status.health_gather import (
    ChainStatus,
    HoldingClaim,
    MergePass,
    Refusal,
    SessionRow,
    chain_status,
    holding_claims,
    next_pick,
)

if TYPE_CHECKING:
    from dev_org.core.board.issues.status_door import BoardIssue

#: The most sessions and holding claims one screen shows: the report fits
#: ~80x24, so a backlog of stale views and hanging claims is counted, then
#: the oldest few named, never dumped whole.
MAX_SESSIONS = 8
MAX_CLAIMS = 5

#: The marks and colours of the report's own states, drawn from the shared
#: vocabulary where one exists. ``live`` wears the vocabulary's running mark
#: painted green because the mandate colours "all well" green; ``stale`` the
#: quiet mark amber; ``checking`` the checking mark amber; ``failed`` the
#: failed mark red; ``done`` the done mark green.
_STATES: dict[str, tuple[str, str]] = {
    "live": ("running", "green"),
    "stale": ("quiet", "amber"),
    "stale-live": ("quiet", "amber"),
    "checking": ("checking", "amber"),
    "failed": ("failed", "red"),
    "done": ("done", "green"),
}
# The render
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class _Style:
    """What the view is drawn with: width, the ASCII marks, and whether colour."""

    width: int
    ascii_marks: bool
    colour: bool


@dataclass(frozen=True)
class HealthFacts:
    """Everything one health screen draws, as one frozen record.

    One record holds the screen's facts and the style it is drawn with, so
    drawing takes one input (the shape the log view and the delivery window
    took, issues #4127 and #4128): a new fact adds a field here, not a
    growing argument list and a matching caller change.
    """

    sessions: list[SessionRow]
    issues: list[BoardIssue]
    live: set[str]
    loop_running: bool
    board_ok: bool
    blocked: str | None
    repo: str
    now: datetime
    style: _Style
    merge: MergePass | None = None
    refusal: Refusal | None = None


def _styled(text: str, colour: str, style: _Style) -> str:
    """``colour`` text, or unchanged when colour is not allowed."""
    return cli_view.paint(text, colour, enabled=style.colour)


def _state_mark(state: str, style: _Style) -> str:
    """One session's mark: the vocabulary's mark in the report's colour."""
    vocab, colour = _STATES[state]
    return _styled(cli_view.mark(vocab, ascii_marks=style.ascii_marks), colour, style)


def _sessions_heading(rows: list[SessionRow]) -> str:
    """The sessions summary: ``2 live, 1 stale, 0 broken``."""
    counts = {"live": 0, "stale": 0, "stale-live": 0, "checking": 0, "failed": 0, "done": 0}
    for row in rows:
        counts[row.state] = counts.get(row.state, 0) + 1
    parts = [
        f"{counts['live']} live" + (f", {counts['stale-live']} stale-live" if counts["stale-live"] else "")
    ]
    if counts["stale"] + counts["stale-live"] + counts["failed"]:
        parts.append(f"{counts['stale'] + counts['stale-live'] + counts['failed']} attention")
    if counts["checking"]:
        parts.append(f"{counts['checking']} checking")
    parts.append(f"{counts['done']} done")
    return ", ".join(parts)


def _chain_line(chain: ChainStatus, style: _Style) -> list[str]:
    """The chain's one or two lines: its links and its moving/blocked/stuck word."""
    if not chain.links:
        return ["chain  no open priority:1 chain"]
    labels = [f"#{number}" for number in chain.links]
    colour = {"moving": "green", "blocked": "amber", "stuck": "red", "done": "green"}[chain.state]
    word = _styled(chain.state, colour, style)
    head = " -> ".join(labels) if style.ascii_marks else " \u2192 ".join(labels)
    lines = [f"chain  {word}: {head}"]
    when = cli_view.paint(chain.why, "grey", enabled=style.colour)
    lines.append(f"       {when}")
    return lines


def _merge_lines(merge: MergePass | None, now: datetime, style: _Style) -> list[str]:
    """The merge-pass row(s): when it last ran, and how long each child call took."""
    if merge is None:
        return []
    if merge.last_ts is None:
        return ["merge  no pass heartbeat yet"]
    # Local HH:MM, with the day named only when it is another day (CLI-R16).
    when = cli_view.moment_short(datetime.fromtimestamp(merge.last_ts, tz=now.tzinfo), now=now)
    face = "red" if merge.silent else "green"
    lines = [f"merge  last pass {cli_view.paint(when, face, enabled=style.colour)}"]
    if merge.silent:
        bound = cli_view.duration(merge.silent_bound_s)
        if merge.longest_call:
            longest = f"{merge.longest_call} ({cli_view.duration(merge.longest_call_s)})"
            lines.append(f"       no pass in >{bound} with open PRs; longest call {longest}")
        else:
            lines.append(f"       no pass in >{bound} with open PRs")
    elif merge.longest_call:
        longest = cli_view.paint(
            f"{merge.longest_call} ({cli_view.duration(merge.longest_call_s)})",
            "amber",
            enabled=style.colour,
        )
        lines.append(f"       longest bounded call: {longest}")
    return lines


def _alarm(*, loop_running: bool, blocked: bool, holds: int, broken: int, merge_silent: bool) -> str:
    """Line 1: the first alarm that holds, then the count that needs you.

    The alarm list is closed (CLI-R9): ``BLOCKED:`` (the night blockage
    script's notice) first, then ``LOOP DOWN:``, then ``MERGE SILENT:`` (the
    watch's merge pass has not run for its bound while there is work to merge),
    then a holding claim (work that took files nobody can touch), then a broken
    (failed) session; otherwise the count that needs the operator. An alarm is
    in capitals, the count in small letters.
    """
    if blocked:
        return "BLOCKED:"
    if not loop_running:
        return "LOOP DOWN:"
    if merge_silent:
        return "MERGE SILENT:"
    if holds:
        return "HOLDING CLAIMS:"
    if broken:
        return "SESSIONS BROKE:"
    return f"{holds + broken} need you"


def render(facts: HealthFacts) -> list[str]:
    """The whole one-screen report, in the five rows the supervisor asks."""
    style = facts.style
    holds = holding_claims(facts.issues, facts.live)
    chain = chain_status(facts.issues, facts.live, loop_running=facts.loop_running)
    broken = [s for s in facts.sessions if s.state == "failed"]

    lines: list[str] = []
    # Line 1: the first alarm that holds, then the count that needs the operator.
    alarm = _alarm(
        loop_running=facts.loop_running,
        blocked=facts.blocked is not None,
        holds=len(holds),
        broken=len(broken),
        merge_silent=bool(facts.merge is not None and facts.merge.silent),
    )
    lines.append(_styled(alarm, "red", style))
    lines.append(cli_view.read_line(facts.repo, facts.now))
    board_state = cli_view.SourceState.OK if facts.board_ok else cli_view.SourceState.UNREACHABLE
    head_sources = [
        cli_view.Source(name="board", state=board_state, read_at=facts.now if facts.board_ok else None)
    ]
    wait_loop = cli_view.Loop(state="running" if facts.loop_running else "stopped", at=facts.now)
    lines.extend(cli_view.header(wait_loop, head_sources, now=facts.now))
    lines.append("")

    # 1. Sessions.
    lines.extend(_session_lines(facts.sessions, style))
    lines.append("")

    # 2. Next.
    lines.extend(_next_lines(facts))
    lines.append("")

    # 3. Holding claims.
    lines.extend(_hold_lines(holds))
    lines.append("")

    # 4. Chain.
    lines.extend(_chain_line(chain, style))
    lines.append("")

    # 4b. The watch's merge pass: when it last ran, and whether it is silent.
    # This is the answer to the supervisor's "when did the watch's merge pass last
    # run?" from one command (issue #580 AC3). A silent pass with work to merge
    # is the fault the watch itself restarts on; the longest bounded child call
    # names the hung call that would otherwise stall the cycle invisibly (AC4).
    lines.extend(_merge_lines(facts.merge, facts.now, style))
    if facts.merge is not None:
        lines.append("")

    # 5. Last real event, consolidated, then the most recent refused delivery.
    lines.extend(_last_lines(facts.sessions, facts.refusal, style))
    return lines


def _next_lines(facts: HealthFacts) -> list[str]:
    """The next-pick row: what the loop would pick, or that nothing is ready."""
    item = next_pick(facts.issues, facts.live)
    if item is None:
        return ["next   nothing is ready"]
    return [f"next   #{item.number} (prio {item.priority}) {item.why}"]


def _session_lines(sessions: list[SessionRow], style: _Style) -> list[str]:
    """The sessions row: a heading, one line per shown session with its fact, and the overflow count."""
    lines = [f"sessions  {_sessions_heading(sessions)}"]
    for row in sessions[:MAX_SESSIONS]:
        age = cli_view.age(row.age) if row.age is not None else "no event"
        mark = _state_mark(row.state, style)
        number = f"#{row.number}"
        left = cli_view.display_width(f"{mark} {number} ") + cli_view.display_width(age) + 1
        room = max(style.width - left, 1)
        title = cli_view.cut(row.title, room, ascii_marks=style.ascii_marks)
        lines.append(f"{mark} {number} {title} {age}")
        if row.fact:
            lines.append(f"    {row.fact}")
    if len(sessions) > MAX_SESSIONS:
        lines.append(f"  ... and {len(sessions) - MAX_SESSIONS} more session(s)")
    return lines


def _hold_lines(holds: list[HoldingClaim]) -> list[str]:
    """The holding-claims row: each claim with no live process and its files, or none."""
    if not holds:
        return ["holds  none"]
    lines = [f"holds  {len(holds)} open claim(s) with no live process"]
    for claim in holds[:MAX_CLAIMS]:
        files = ", ".join(sorted(claim.files))
        lines.append(f"  {claim.holder} holds: {files}")
    if len(holds) > MAX_CLAIMS:
        lines.append(f"  ... and {len(holds) - MAX_CLAIMS} more holding claim(s)")
    return lines


def _last_lines(sessions: list[SessionRow], refusal: Refusal | None, style: _Style) -> list[str]:
    """The consolidated last-event line, then the most recent refusal's.

    One line gives the newest and the oldest real event across the sessions,
    whose own ages stand on their rows, so a busy board still fits one screen
    (CLI-R48). Then, when there is one, the most recent refused delivery
    with its why and next step (t-GH-615), so an operator who runs the view
    after a quiet night sees the cause, not a vanished log line.
    """
    return [_last_line(sessions), *_refusal_lines(refusal, style)]


def _last_line(sessions: list[SessionRow]) -> str:
    """``last   newest 6m ago (#10), oldest 3h ago (#11)``, or that no session has an event."""
    dated = sorted((row for row in sessions if row.age is not None), key=lambda row: row.age or 0.0)
    if not dated:
        return "last   no session has a real event"
    newest, oldest = dated[0], dated[-1]
    line = f"last   newest {cli_view.age(newest.age or 0.0)} (#{newest.number})"
    if oldest is newest:
        return line
    return f"{line}, oldest {cli_view.age(oldest.age or 0.0)} (#{oldest.number})"


def _refusal_lines(refusal: Refusal | None, style: _Style) -> list[str]:
    """The most recent refused delivery's lines, its next step included.

    After a quiet night an operator sees the cause and what to do (t-GH-615),
    red like the broken state it is: the refused issue's short error and the
    exact next step (the command or edit), never a vanished log line. Returns
    no lines when there is no recent refusal to surface.
    """
    if refusal is None:
        return []
    who = f"#{refusal.external_id.removeprefix('GH-')}" if refusal.external_id else "board"
    lines = [_styled(f"refused  {who}: {refusal.error}", "red", style)]
    if refusal.why:
        lines.append(f"   why:  {refusal.why}")
    lines.append(f"   next: {refusal.next}")
    return ["", *lines]
