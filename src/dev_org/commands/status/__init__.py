"""The ``status`` command: what runs, what is next, what needs you (CLI-R9-CLI-R13).

One screen answers "what is going on": the first line counts what needs the
operator and names the first alarm that holds; the header says when the view
was read and whether the loop is alive; then RUNNING, CHECKING, NEXT, TODAY
and NEEDS YOU, in that order, every open issue that is not an epic in
exactly one block; and last, what waits on the operator, each item ending
with the command that answers it.

The facts come from three sources through the seams below — the board, the
durable log and the loop's own state — so the view reads them the same way
in production and in a test, and the view's words come from
:mod:`dev_org.cli_view`, the vocabulary every view shares.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org import cli_shell, cli_view, hub_repo, loop_control, service
from dev_org.commands.status import health_gather as _health
from dev_org.core import board as board_core
from dev_org.core import flow_rate, loop_handover
from dev_org.core.views import overview, windows

if TYPE_CHECKING:
    import argparse
    from collections.abc import Iterable

    from dev_org.core.board import BoardIssue
    from dev_org.state.models import Attempt
    from dev_org.state.store import Store

# One issue, its newest attempt, and the state word its line two starts with.
type Entry = "tuple[BoardIssue, Attempt | None, str]"

#: The deliveries that may run at once (the overview's ``1 of 2``).
AT_ONCE = 2

#: The time an attempt gets before it is out of time (the ``of 30m``).
ATTEMPT_BUDGET = timedelta(minutes=30)

#: A block shows at most this many issues, then ``  and N more``; NEEDS YOU
#: is never shortened (CLI-R11).
MAX_SHOWN = 5


# --------------------------------------------------------------------------
# The seams: the board, the log, the loop, the clock. A test replaces each.
# --------------------------------------------------------------------------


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


def _loop_state(*, board_ok: bool) -> cli_view.Loop:
    """What the loop is doing, from what this process can see of it.

    A stop request marker means the operator stopped the loop. A board that
    cannot be reached pauses the loop (the delivery page, CLI-R9). Otherwise
    the loop runs. A lost loop is named by the lock it writes; until the loop
    writes one, this reader never claims one.
    """
    if not board_ok:
        return cli_view.Loop(state="paused", at=_now(), cause="the board cannot be reached")
    if loop_control.STOP_MARKER.exists():
        return cli_view.Loop(state="stopped", at=_now())
    return cli_view.Loop(state="running")


def _issue_number(task_id: str, external_id: str | None) -> str | None:
    """The issue number a stored task stands for, when it stands for one.

    A task carries the board's own id in ``external_id``, and the loop names
    its tasks ``t-GH-<number>``; either way the number is the issue the
    operator types.
    """
    if external_id and external_id.isdigit():
        return external_id
    if task_id.startswith("t-GH-"):
        number = task_id.removeprefix("t-GH-")
        if number.isdigit():
            return number
    return None


def _attempt_of(store: Store | None, number: str) -> Attempt | None:
    """The newest attempt of the issue's task, or None when there is none."""
    if store is None:
        return None
    newest: Attempt | None = None
    for task in store.all_tasks():
        if _issue_number(task.id, task.external_id) != number:
            continue
        for attempt in store.attempts_for_task(task.id):
            if newest is None or attempt.started_at > newest.started_at:
                newest = attempt
    return newest


def _last_sign(store: Store | None, attempt: Attempt | None) -> datetime | None:
    """The newest event of an attempt: its last sign of life."""
    if store is None or attempt is None:
        return None
    newest: datetime | None = None
    for event in store.events_for_attempt(attempt.id):
        if newest is None or event.occurred_at > newest:
            newest = event.occurred_at
    return newest


#: The lifecycle markers the supervisor (the night watch) uses to decide whether
#: a delivery is live: an *opening* marker opens a session/lane, a *closing* one
#: puts it to rest (t-GH-607, ADR-DEV-025). Status applies the same rule, so a
#: stale session a restart left behind is never counted as a running lane.
_LIVE_OPEN = frozenset({"session.started", "loop.picked"})
_LIVE_CLOSE = frozenset({"session.ended", "loop.delivered", "loop.failed", "delivery.finished"})
_LIVE_MARKERS = _LIVE_OPEN | _LIVE_CLOSE


def _newest_lane(events: Iterable[object]) -> tuple[bool, str | None]:
    """The supervisor's liveness of an attempt and the lane it ran in.

    Live exactly when the newest lifecycle marker opens a session that no
    later close has put to rest — the same rule the night watch uses. The
    lane is the one the newest open marker carried.
    """
    newest: object | None = None
    newest_at: datetime | None = None
    for event in events:
        seen = getattr(event, "event_type", None)
        if seen not in _LIVE_MARKERS:
            continue
        occurred = getattr(event, "occurred_at", None)
        if newest_at is None or (occurred is not None and occurred >= newest_at):
            newest_at = occurred
            newest = event
    if newest is None:
        return False, None
    event_type = getattr(newest, "event_type", "")
    payload = getattr(newest, "payload", None)
    if not isinstance(payload, dict):
        payload = {}
    lane = str(payload["lane"]) if isinstance(payload.get("lane"), str) else None
    live = event_type in _LIVE_OPEN
    return live, lane


def _lane_facts(
    store: Store | None, attempt: Attempt | None
) -> tuple[bool, str | None, str | None, str | None, str | None, str | None]:
    """Whether an attempt is a live lane, and its lane, agent, node, model, PR.

    ``live`` is decided by the supervisor's liveness rule (t-GH-607): an
    attempt is live exactly when its newest lifecycle marker opens a session
    (``session.started``/``loop.picked``) that no later closing marker
    (``session.ended``/``loop.delivered``/``loop.failed``/``delivery.finished``)
    has put to rest. This is the same rule the night watch uses to decide the
    loop is busy, so a stale session a restart left behind is never counted as
    a running lane. The lane, agent, node and model come back from the same
    events where the log journals them (the agent is the ``session.started``
    event's own ``source``, the engine that ran the delivery), and the pull
    request from ``pr.opened``.

    When the log cannot say (no store, or an attempt with no recorded run
    identity), the attempt keeps the historical reading: a ``running`` attempt
    is treated as live, so an unreadable log never silently hides running work.
    """
    if store is None or attempt is None:
        return True, None, None, None, None, None
    try:
        events = store.events_for_attempt(attempt.id)
    except Exception:  # noqa: BLE001 - an unreadable log falls back to "running"
        return True, None, None, None, None, None
    if not events:
        return True, None, None, None, None, None
    live, lane = _newest_lane(events)
    agent: str | None = None
    node: str | None = None
    model: str | None = None
    pr: str | None = None
    for event in events:
        payload = event.payload if isinstance(event.payload, dict) else {}
        if event.event_type == "session.started":
            if event.source:
                agent = str(event.source)
            if isinstance(payload.get("model"), str):
                model = str(payload["model"])
            if isinstance(payload.get("node"), str):
                node = str(payload["node"])
        elif event.event_type == "pr.opened" and isinstance(payload.get("pr"), (int, str)):
            pr = str(payload["pr"])
    return live, lane, agent, node, model, pr


def _settle(store: Store | None, attempt: Attempt, *, now: datetime) -> tuple[Attempt, bool]:
    """A running attempt as it really stands, and whether its session answers.

    An attempt past its claim whose session does not answer is written as
    ended ("died, no ending recorded", GH-990). When the log cannot say (no
    store, or no events recorded), it answers while its claim holds.
    """
    if store is None:
        return attempt, True
    try:
        events = store.events_for_attempt(attempt.id)
    except Exception:  # noqa: BLE001 - an unreadable log keeps the historical reading
        return attempt, True
    answers = service.attempt_answers(events, now) if events else service.attempt_claim_live(attempt, now)
    return service.settle_dead_attempt(store, attempt, now=now, answers=answers), answers


# --------------------------------------------------------------------------
# The classification: every open issue that is not an epic in one block
# --------------------------------------------------------------------------


def _needs_you_kind(issue: BoardIssue, attempt: Attempt | None) -> str | None:
    """What the issue asks of the operator, or None when it asks nothing."""
    if attempt is not None and attempt.status == "waiting":
        return "question"
    if attempt is not None and attempt.status == "interrupted":
        return "stopped"
    labels = issue.labels
    if "partial" in labels or "needs:split" in labels:
        return "split"
    if "needs:human" in labels or "needs:decision" in labels:
        return "question"
    return None


def _classify(issues: list[BoardIssue], store: Store | None, *, now: datetime) -> dict[str, list[Entry]]:
    """Every open issue that is not an epic, in exactly one block (CLI-R11).

    Quiet counts in RUNNING, failed in NEXT, partial in NEEDS YOU; an issue
    not marked ready or lacking its files waits in NEXT.
    """
    names = ("running", "checking", "next", "today", "needs_you")
    blocks: dict[str, list[Entry]] = {name: [] for name in names}
    for issue in issues:
        if "type:epic" in issue.labels:
            continue
        attempt = _attempt_of(store, issue.external_id)
        kind = _needs_you_kind(issue, attempt)
        if kind is not None:
            blocks["needs_you"].append((issue, attempt, kind))
        elif attempt is not None and attempt.status == "running":
            attempt, answers = _settle(store, attempt, now=now)
            if attempt.status != "running":
                # Past its claim with nothing alive: written as ended (GH-990).
                blocks["next"].append((issue, attempt, "died"))
                continue
            live, _lane, _agent, _node, _model, _pr = _lane_facts(store, attempt)
            if not live or not service.attempt_running(attempt, now=now, answers=answers):
                # A stale session a restart left behind: the newest lifecycle
                # marker closed it, so it is not a running lane (t-GH-607). It
                # waits in NEXT for a pick, never counted as running capacity.
                blocks["next"].append((issue, attempt, "stale"))
                continue
            seen = _last_sign(store, attempt)
            quiet = seen is not None and (now - seen) >= cli_view.QUIET_AFTER
            blocks["running"].append((issue, attempt, "quiet" if quiet else "running"))
        elif attempt is not None and attempt.status == "failed":
            blocks["next"].append((issue, attempt, "failed"))
        elif attempt is not None and attempt.status == "completed":
            block, state = _place_completed(issue, attempt, now)
            blocks[block].append((issue, attempt, state))
        elif board_core.eligible(issue) is None:
            blocks["next"].append((issue, attempt, "ready"))
        else:
            blocks["next"].append((issue, attempt, "waiting"))
    return blocks


def _place_completed(issue: BoardIssue, attempt: Attempt, now: datetime) -> tuple[str, str]:
    """Where a completed attempt stands: checking, done today, or the gates."""
    if issue.has_open_pr:
        return "checking", "checking"
    if _ended_today(attempt, now):
        return "today", "done"
    if board_core.eligible(issue) is None:
        return "next", "ready"
    return "next", "waiting"


def _ended_today(attempt: Attempt | None, now: datetime) -> bool:
    """Whether an attempt ended since local midnight (the TODAY block)."""
    if attempt is None or attempt.ended_at is None:
        return False
    return _is_today(attempt.ended_at, now)


def _is_today(moment: datetime, now: datetime) -> bool:
    """Whether a moment lies since local midnight."""
    midnight = now.astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    return cli_view.local(moment) >= midnight


def _today_endings(
    store: Store | None, open_numbers: frozenset[str], *, now: datetime
) -> dict[str, set[str]]:
    """The issues merged, failed or ended partial today, read from the log (t-GH-991).

    The board lists only open issues, and an issue closes when its pull
    request merges, so today's merges are read here from every task the log
    holds: a ``pr.merged`` event today, or a completed newest attempt that
    ended today on an issue the board no longer lists as open. A newest
    attempt that failed today counts as failed, and one whose events name a
    partial outcome today counts as partial. Each issue lands in one count
    at most, a merge first. An unreadable log answers with no endings.
    """
    endings: dict[str, set[str]] = {"merged": set(), "failed": set(), "partial": set()}
    if store is None:
        return endings
    try:
        for task in store.all_tasks():
            number = _issue_number(task.id, task.external_id)
            if number is None:
                continue
            kind = _ending_of(store, task.id, number in open_numbers, now=now)
            if kind is not None:
                endings[kind].add(number)
    except Exception:  # noqa: BLE001 - an unreadable log adds nothing to the counts
        return {"merged": set(), "failed": set(), "partial": set()}
    endings["failed"] -= endings["merged"]
    endings["partial"] -= endings["merged"] | endings["failed"]
    return endings


def _ending_of(store: Store, task_id: str, is_open: bool, *, now: datetime) -> str | None:  # noqa: FBT001
    """How one task ended today: ``merged``, ``failed``, ``partial``, or None."""
    events = store.events_for_task(task_id)
    if any(e.event_type == "pr.merged" and _is_today(e.occurred_at, now) for e in events):
        return "merged"
    newest: Attempt | None = None
    for attempt in store.attempts_for_task(task_id):
        if newest is None or attempt.started_at > newest.started_at:
            newest = attempt
    if newest is None or not _ended_today(newest, now):
        return None
    if newest.status == "failed":
        return "failed"
    partial = any(
        e.attempt_id == newest.id and isinstance(e.payload, dict) and e.payload.get("outcome") == "partial"
        for e in events
    )
    if partial:
        return "partial"
    if newest.status == "completed" and not is_open:
        return "merged"
    return None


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
    budget = cli_view.limit(ATTEMPT_BUDGET.total_seconds())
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
        band = f", priority {board_core.priority_of(issue)}" if _has_priority(issue) else ""
        if picked == issue.external_id:
            return f"ready{band}, next to be picked"
        return f"ready{band}"
    blockers = board_core.open_dependencies(issue)
    if blockers:
        return f"waiting for #{min(blockers, key=int)}"
    if board_core.READY_LABEL not in issue.labels:
        return "waiting to be marked ready"
    return "waiting for its list of files"


@dataclass(frozen=True)
class _View:
    """What every line of the view needs to know about the moment and the page."""

    now: datetime
    width: int
    ascii_marks: bool
    picked: str | None = None
    store: Store | None = None


def _state_line(issue: BoardIssue, attempt: Attempt | None, state: str, view: _View) -> str:
    """Line two: the state word, then the fact that matters (CLI-R10)."""
    if state in ("checking", "failed", "done"):
        return _in_flight_line(attempt, state, now=view.now)
    if state == "stale":
        return "stale session: not a running lane, left by a restart"
    if state == "died":
        return service.DIED_NO_ENDING
    if state in ("running", "quiet"):
        _live, lane, agent, node, model, pr = _lane_facts(view.store, attempt)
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


# --------------------------------------------------------------------------
# The command
# --------------------------------------------------------------------------


def _order_blocks(blocks: dict[str, list[Entry]]) -> tuple[list[Entry], list[Entry]]:
    """The order CLI-R11 fixes: longest-standing first, pick order, newest last.

    Returns the ready and the waiting entries of NEXT, after the blocks have
    been put in their order; the caller reads the other blocks as they stand.
    """

    def started_first(entry: Entry) -> float:
        started = entry[1].started_at if entry[1] is not None else None
        return cli_view.local(started).timestamp() if started else 0.0

    def wait_key(entry: Entry) -> tuple[int, float, int]:
        ended = entry[1].ended_at if entry[1] is not None else None
        if ended is None:
            return (1, 0.0, int(entry[0].external_id))
        return (0, cli_view.local(ended).timestamp(), int(entry[0].external_id))

    blocks["running"].sort(key=started_first)
    blocks["checking"].sort(key=started_first)
    ready = [entry for entry in blocks["next"] if entry[2] == "ready"]
    waiting = [entry for entry in blocks["next"] if entry[2] != "ready"]
    ready.sort(key=lambda entry: (board_core.priority_of(entry[0]), int(entry[0].external_id)))
    blocks["needs_you"].sort(key=wait_key)
    blocks["today"].sort(key=lambda entry: int(entry[0].external_id))
    blocks["next"] = ready + waiting
    return ready, waiting


def _sources(*, board_ok: bool, log_ok: bool, board_error: str, now: datetime) -> list[cli_view.Source]:
    """The two sources the overview reads, with what each could not say."""
    return [
        cli_view.Source(
            name="board",
            state=cli_view.SourceState.OK if board_ok else cli_view.SourceState.UNREACHABLE,
            read_at=now if board_ok else None,
            since=None if board_ok else now,
            reason=None if board_ok else board_error,
        ),
        cli_view.Source(
            name="log",
            state=cli_view.SourceState.OK if log_ok else cli_view.SourceState.UNREACHABLE,
            read_at=now if log_ok else None,
            since=None if log_ok else now,
            reason=None if log_ok else "the durable log cannot be read",
        ),
    ]


def status(args: argparse.Namespace) -> int:
    """Show what runs, what is next, and what needs the operator (CLI-R9-CLI-R13).

    ``dev-org status`` (and ``dev-org`` alone, CLI-R2) answers "what is
    going on" in one screen: the first line counts what needs the operator
    and names the first alarm that holds; the header says when it was read
    and whether the loop is alive; RUNNING, CHECKING, NEXT, TODAY and NEEDS
    YOU follow in that order, each with its count, every open issue that is
    not an epic in exactly one block; and last, what waits on the operator,
    each item ending with the command that answers it.

    With ``--watch`` the same overview runs as one process (window 0 of the
    ``devorg`` session, TMUX-R13): it reads the trace only from where it last
    stopped, redraws the view in place on its own cadence, and never starts a
    fresh ``dev-org status`` every round (t-GH-769).

    With ``--json`` the same view model prints as one ``dev-org.view.v1``
    document (P14), for scripts and agents.
    """
    if getattr(args, "watch", None):
        return _watch()
    if getattr(args, "json", False):
        # The document carries no refusal line, so the long trace is not read.
        overview = read_overview([], getattr(args, "repo", None))
        cli_shell.result(json.dumps(overview_document(overview)))
        return 0
    records = service._read_trace_records(service.CONFIG_DIR / "follow.jsonl")
    lines, show_hint = _overview_lines(records, getattr(args, "repo", ""))
    if show_hint:
        cli_shell.hint("nothing runs and nothing is ready: mark an issue ready on the board")
    for line in lines:
        cli_shell.result(line)
    return 0


@dataclass(frozen=True)
class Overview:
    """The overview's view model: what was read, sorted into its blocks.

    The text lines and the ``dev-org.view.v1`` document are both drawn from
    this one object (P14), so a script and a person read the same facts.
    """

    now: datetime
    repo: str
    loop: cli_view.Loop
    sources: list[cli_view.Source]
    blocks: dict[str, list[Entry]]
    ready: list[Entry]
    waiting: list[Entry]
    view: _View
    trace_records: list[dict[str, object]]
    #: The issues the log says merged, failed or ended partial today, open
    #: or closed (t-GH-991); the counts of TODAY add the open blocks to these.
    endings: dict[str, set[str]] = field(default_factory=dict)

    @property
    def board_ok(self) -> bool:
        """Whether the board answered this read."""
        return self.sources[0].state is cli_view.SourceState.OK

    @property
    def log_ok(self) -> bool:
        """Whether the durable log answered this read."""
        return self.sources[1].state is cli_view.SourceState.OK

    @property
    def picked(self) -> str | None:
        """The issue the next pick takes, or None when nothing is ready."""
        return self.view.picked

    def today_counts(self) -> tuple[int, int, int]:
        """How many deliveries merged, failed and ended partial today, each once.

        The open blocks and the log's endings are joined by issue number, so
        a merge whose issue closed today counts, and nothing counts twice.
        """
        now = self.now
        merged = {e[0].external_id for e in self.blocks["today"]} | self.endings.get("merged", set())
        failed = {
            e[0].external_id for e in self.blocks["next"] if e[2] == "failed" and _ended_today(e[1], now)
        } | self.endings.get("failed", set())
        partial = {
            e[0].external_id for e in self.blocks["needs_you"] if e[2] == "split" and _ended_today(e[1], now)
        } | self.endings.get("partial", set())
        failed -= merged
        partial -= merged | failed
        return len(merged), len(failed), len(partial)


def read_overview(trace_records: list[dict[str, object]], repo: str | None = None) -> Overview:
    """Read the hub's board (or ``repo``) and the log once, and sort every open issue into a block."""
    now = _now()
    repo = repo or hub_repo.hub_repository()
    board_ok, board_error = True, ""
    try:
        issues = _board(repo)
    except Exception as error:  # noqa: BLE001 - every board failure is one answer: paused
        issues, board_ok, board_error = [], False, str(error)
    store = _store()
    log_ok = store is not None
    loop = _loop_state(board_ok=board_ok)
    sources = _sources(board_ok=board_ok, log_ok=log_ok, board_error=board_error, now=now)
    blocks = _classify(issues, store, now=now)
    open_numbers = frozenset(issue.external_id for issue in issues)
    endings = _today_endings(store, open_numbers, now=now) if board_ok else {}
    ready, waiting = _order_blocks(blocks)
    picked = ready[0][0].external_id if ready else None
    view = _View(
        now=now, width=cli_view.view_width(), ascii_marks=cli_view.ascii_marks(), picked=picked, store=store
    )
    return Overview(
        now=now,
        repo=repo,
        loop=loop,
        sources=sources,
        blocks=blocks,
        ready=ready,
        waiting=waiting,
        view=view,
        trace_records=trace_records,
        endings=endings,
    )


def _overview_lines(trace_records: list[dict[str, object]], repo: str = "") -> tuple[list[str], bool]:
    """The status rows and whether to hint that nothing runs and nothing is ready.

    Shared by the one-shot command and the ``--watch`` loop, so both draw the
    same screen. ``trace_records`` is the trace the caller already read — whole
    for a one-shot, only-new for a refresh — so the expensive 147k-line trace
    read is the caller's choice (t-GH-769).
    """
    overview = read_overview(trace_records, repo)
    return overview_lines(overview), (not overview.blocks["running"] and overview.picked is None)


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
    lines.extend(_block("RUNNING", f"{len(blocks['running'])} of {AT_ONCE}", blocks["running"], view))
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
        _live, lane, agent, node, model, pr = _lane_facts(overview.view.store, attempt)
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
        "flow": flow_rate.status_document(service.CONFIG_DIR / "follow.jsonl", overview.now),
    }
    return cli_view.view_document("status", read_at=overview.now, body=body)


def _watch() -> int:
    """``dev-org status --watch``: the overview as one process, drawn in place.

    Window 0 of the ``devorg`` session uses this (TMUX-R13): one process that
    reads the trace only from where it stopped (``_TraceTail``), renders the
    overview to the pane and redraws it in place on the TMUX-R12 cadence, and
    never starts a fresh ``dev-org status`` — each restart re-loading the whole
    program, the whole trace and the database (t-GH-769).
    """
    tail = service._TraceTail(service.CONFIG_DIR / "follow.jsonl")
    first = True

    def refresh() -> bool:
        nonlocal first
        lines, _show_hint = _overview_lines(tail.read())
        try:
            size = os.get_terminal_size(sys.stdout.fileno())
        except OSError:
            size = None
        if size is None:
            # Not a terminal: the overview cannot be redrawn in place, so print
            # it once like the one-shot command rather than busy-wait.
            for line in lines:
                cli_shell.result(line)
            return False
        drawn = overview.render_overview(lines, height=size.lines, read_at=datetime.now().astimezone())
        sys.stdout.write(windows.in_place_frame(drawn, clear=first))
        sys.stdout.flush()
        first = False
        return True

    windows.ViewLoop(refresh).run()
    return 0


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


def needs_you_count() -> int:
    """How many items still need the operator (CLI-R25), as the overview counts them.

    The count the ``answer`` command ends with. When the board cannot be read
    the count cannot be known: the overview would open with an alarm, so this
    returns 0 and the caller reads that as "cannot count".
    """
    try:
        issues = _board(hub_repo.hub_repository())
    except Exception:  # noqa: BLE001 - a lost board is "cannot count", never a crash
        return 0
    blocks = _classify(issues, _store(), now=_now())
    return len(blocks["needs_you"])


__all__ = [
    "Overview",
    "entry_document",
    "needs_body",
    "needs_you_count",
    "needs_you_lines",
    "overview_document",
    "overview_lines",
    "read_overview",
    "status",
]
