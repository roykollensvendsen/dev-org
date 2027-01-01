"""The health screen's facts: what it reads and what it decides from them.

The board, the durable log, the process table and the watch's heartbeat are
read through the seams below, so a test replaces each. The pure functions
after them decide which session is live, what the loop would pick next, which
claims hang, and how the priority chain stands. Drawing lives in
:mod:`dev_org.entries.commands.status.health_render`.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Protocol

from dev_org.core.board.issues import status_door
from dev_org.entries.cli import cli_view
from dev_org.foundation.state.trace_records.recovery import RecoveryStore
from dev_org.foundation.state.trace_records.trace import TraceRecords, load_trace
from dev_org.service import settings
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from dev_org.core.board.issues.status_door import BoardIssue


class HealthRecords(TraceRecords, status_door.WorkRecords, Protocol):
    """The issues, attempts and events the trace is loaded into and the work rows are read from."""


#: The repository the command reads, as ``status`` and ``next`` name it.
REPO = "roykollensvendsen/dev-org"

#: A session whose last real event is older than this is a stale view; a
#: stale view with a live process names that process (the work view's own
#: freshness window, so the command and the work view agree on "stale").
STALE_AFTER_VIEW = status_door.STALE_AFTER

#: A delivery that ended longer than this ago is history, not a session the
#: tilsyn watches: only an in-flight run, or one that ended within this
#: window (a pull request still checking, a failure today), is a "session".
SESSION_WINDOW = timedelta(hours=6)


#: The template a delivery process command line takes when it renders a live
#: session, exactly the tags the night blockage script and the watch search
#: for (scripts/night-blockage.sh, scripts/night-watch.sh).
_LIVE_FOLLOW = re.compile(r"dev-org follow \S* --cursor devorg-t-GH-(\d+)")
_LIVE_TMUX = re.compile(r"DEV-ORG t-GH-(\d+)")


# --------------------------------------------------------------------------
# The seams: the board, the trace, the process table, the clock.
# A test replaces each.
# --------------------------------------------------------------------------


def _now() -> datetime:
    """The moment the view is read, in local time."""
    return datetime.now().astimezone()


def _board(repo: str) -> list[BoardIssue]:
    """Every open issue, as the selector sees it."""
    return status_door.open_issues(board_wiring.fetch_open_issues, repo)


#: The narrow in-memory store the trace is loaded into, offering only the
#: issues, attempts and events the health screen reads (epic #2917). A test
#: replaces it with its own narrow double to prove the command never reaches
#: for another kind of record.
InMemoryStore = RecoveryStore


def _trace_rows() -> list[dict[str, object]]:
    """The durable-log work rows.

    Reads the same ``follow.jsonl`` the watch and the blockage script read,
    into the narrow in-memory records it needs, and takes the work view over
    them (issue #112): one row per delivery run, with its status, its last
    real event's age and the engine's own last reported progress. An
    unreadable or absent trace yields no rows, never a fabricated answer.
    """
    trace = settings.CONFIG_DIR / "follow.jsonl"
    return _work_rows(InMemoryStore(), trace, now=datetime.now(UTC))


def _work_rows(records: HealthRecords, trace: Path, *, now: datetime) -> list[dict[str, object]]:
    """The work view's rows over ``trace``, loaded into ``records``, which offer only these operations."""
    load_trace(trace, records)
    return status_door.WorkView(store=records, now=now).snapshot()


def _live_issues() -> set[str]:
    """The GH numbers a live delivery process is working on, or empty.

    Scans the process table for the delivery tags the night blockage script
    and the watch use to tell a live session from an aborted one: a ``follow``
    process carrying its cursor on ``devorg-t-GH-<n>``, or a tmux/engine
    process whose command line names ``t-GH-<n>``. A process table that cannot
    be read (no ``ps``, a failure) yields empty, so nothing is counted live
    it cannot be sure of.
    """
    ps = shutil.which("ps")
    if ps is None:
        return set()
    try:
        probe = subprocess.run(  # noqa: S603 - ps with our own arguments
            [ps, "-eo", "args="],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except OSError, subprocess.TimeoutExpired:
        return set()
    found: set[str] = set()
    for line in probe.stdout.splitlines():
        match = _LIVE_FOLLOW.search(line)
        if match is not None:
            found.add(match.group(1))
        match = _LIVE_TMUX.search(line)
        if match is not None:
            found.add(match.group(1))
    return found


def _loop_running() -> bool:
    """Whether a ``work --loop`` process is alive (the loop's own pattern)."""
    ps = shutil.which("ps")
    if ps is None:
        return False
    try:
        probe = subprocess.run(  # noqa: S603 - ps with our own arguments
            [ps, "-eo", "args="],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except OSError, subprocess.TimeoutExpired:
        return False
    return any("dev-org work --loop" in line for line in probe.stdout.splitlines())


def _blocked() -> str | None:
    """The BLOCKED notice path, or None when the loop is not blocked.

    The night blockage script (scripts/night-blockage.sh) writes a
    ``BLOCKED.md`` when the loop cannot make progress (disk, aborted
    branches, a grind) and clears it on recovery. Health reads that file's
    existence, never its contents, to put the same broken state in red on
    line 1 that the watch and the morning report already show.
    """
    blocked = settings.CONFIG_DIR / "BLOCKED.md"
    return str(blocked) if blocked.exists() else None


#: The watch's merge-pass heartbeat (scripts/night-watch.sh writes one field
#: per line into ``night-watch-heartbeat`` after every merge pass, the twin of
#: ``loop-code-state``). Health and the tilsyn read the same file, so "when did
#: the watch's merge pass last run?" is one command or one file (issue #580 AC3).
#: None reads it from the config folder of the moment, so a run with its own
#: folder never reads the operator's (issue #6104); a test may name a file.
MERGE_PASS_HEARTBEAT: Path | None = None


def _heartbeat_path() -> Path:
    """The heartbeat file: the one named above, else the config folder's own."""
    return MERGE_PASS_HEARTBEAT or settings.CONFIG_DIR / "night-watch-heartbeat"


# --------------------------------------------------------------------------
# The classification: one report field per function, each pure over its seams
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Refusal:
    """The most recent refused delivery, with the next step an operator can take.

    ``external_id`` is the issue refused (``GH-<n>``, or empty for a whole-board
    refusal); ``error`` is the short line; ``why`` the cause; ``next`` the exact
    command or edit; ``age`` is its age in seconds (None when undetermined).
    t-GH-615: a refused delivery must carry its full diagnosis to the view,
    not a bare ``loop.failed`` line to a log nobody reads by default.
    """

    external_id: str
    error: str
    why: str
    next: str
    age: float | None


def last_refusal(records: list[dict[str, object]], *, now: datetime) -> Refusal | None:
    """The most recent refused delivery on the trace, or None.

    Reads the trace's ``loop.failed`` events that carry the full diagnosis
    (the ``why`` and ``next`` fields t-GH-615 journals), newest first, and
    returns the newest one. A record without the diagnosis fields is not
    a carried refusal and is passed over; records without a readable time are
    sorted last by their age being unknown. Malformed records never fabricate
    a refusal.
    """
    newest: tuple[float | None, Refusal] | None = None
    for record in records:
        refusal = _refusal_of(record, now=now)
        if refusal is None:
            continue
        if newest is None or _older_or_unknown(newest[0], refusal.age):
            newest = (refusal.age, refusal)
    return newest[1] if newest is not None else None


def _age_since(stamp: object, *, now: datetime) -> float | None:
    """Seconds from an ISO time to now, never below zero; None when it is not a readable time."""
    if not isinstance(stamp, str):
        return None
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return max((now - moment.astimezone()).total_seconds(), 0.0)


def _refusal_of(record: dict[str, object], *, now: datetime) -> Refusal | None:
    """The refusal one trace record carries, or None when it carries no full diagnosis."""
    if record.get("event_type") != "loop.failed":
        return None
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return None
    why = payload.get("why")
    nxt = payload.get("next")
    if not isinstance(why, str) or not isinstance(nxt, str):
        return None  # not a carried refusal (no full diagnosis)
    return Refusal(
        external_id=str(payload.get("external_id") or ""),
        error=str(payload.get("error") or "the delivery was refused"),
        why=why,
        next=nxt,
        age=_age_since(record.get("occurred_at"), now=now),
    )


def _older_or_unknown(current: float | None, candidate: float | None) -> bool:
    """Whether a candidate refusal supersedes the current newest one.

    A readable candidate older-clock ordering: a candidate with a known older
    age is newer (closer to now); a candidate with unknown age supersedes only
    when nothing better is known. The trace is read newest-first, so the first
    refusal with the latest time stands.
    """
    if candidate is None:
        return False
    if current is None:
        return True
    return candidate < current


@dataclass(frozen=True)
class MergePass:
    """The watch's merge-pass heartbeat: when it last ran, and whether it is silent.

    ``last_ts`` is the epoch the watch wrote after its most recent merge pass
    (None when none is recorded); ``silent_bound_s`` is how long a pass may go
    without a heartbeat before it is a fault while not blocked with open
    non-draft PRs; ``longest_call`` names the longest bounded per-cycle child
    call (issue #580 AC4), so a chronically slow or hung call is visible.
    ``silent`` is true when the pass has not run for longer than the bound.
    """

    last_ts: float | None
    silent_bound_s: int
    longest_call_s: int
    longest_call: str
    silent: bool


#: The heartbeat file's fields the health view reads.
_HEARTBEAT_FIELDS = frozenset({"last_pass_ts", "silent_bound_s", "longest_call_s", "longest_call"})


def _read_number[N, D](raw: str | None, convert: Callable[[str], N], default: D) -> N | D:
    """One heartbeat number, or the default when the field is absent or unreadable."""
    if raw is None:
        return default
    try:
        return convert(raw)
    except ValueError:
        return default


def _merge_pass_heartbeat(
    *,
    now: datetime,
) -> MergePass:
    """The watch's merge-pass state, read from its heartbeat file (one source of truth).

    The watch writes ``night-watch-heartbeat`` (one field per line) after every
    merge pass and reconciles it fresh on a self-restart; the tilsyn and the
    health view read exactly that file, so "when did the merge pass last run?"
    comes from one command or one file (issue #580 AC3). An absent or unreadable
    heartbeat yields no last time and never fabricates a silence — a fresh watch
    is not yet silent. ``silent`` is decided by the same bound the watch itself
    uses.
    """
    try:
        text = _heartbeat_path().read_text(encoding="utf-8")
    except OSError:
        text = ""
    fields: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, raw = line.partition("=")
        if sep and key in _HEARTBEAT_FIELDS:
            fields[key] = raw.strip()  # the last line naming a field wins
    last = _read_number(fields.get("last_pass_ts"), float, None)
    # The watch's MERGE_SILENT_AFTER_S default, until the pass names it.
    silent_bound = _read_number(fields.get("silent_bound_s"), int, 900)
    longest_call_s = _read_number(fields.get("longest_call_s"), lambda raw: int(float(raw)), 0)
    longest_call = fields.get("longest_call", "")
    silent = last is not None and (now.timestamp() - last) > silent_bound
    return MergePass(
        last_ts=last,
        silent_bound_s=silent_bound,
        longest_call_s=longest_call_s,
        longest_call=longest_call,
        silent=silent,
    )


@dataclass(frozen=True)
class SessionRow:
    """One delivery session: its issue, state, and the fact that fills it.

    ``state`` is one of ``live``, ``stale``, ``stale-live``, ``checking``,
    ``failed``, ``done``. ``age`` is the age of the last real event in
    seconds (None when there is none). ``fact`` is the human line under the
    session: the engine's last progress, or why it is stale.
    """

    number: str
    title: str
    state: str
    age: float | None
    fact: str


def _session_state(*, proc_live: bool, recent: bool, row_status: str, has_open_pr: bool) -> str:
    """One session's state from its row, process and clock facts.

    A running attempt with a recent sign of life (or a live process) is
    ``live``; a running attempt whose view has gone stale but whose process
    is still alive is ``stale-live`` (named as such, never counted live);
    a running attempt with a stale view and no live process is ``stale``.
    A completed attempt waits on its pull request: ``checking``; a failed
    or interrupted one is ``failed`` (attention), anything else under a
    completed status is ``done``.
    """
    if row_status == "running":
        if recent:
            return "live"
        return "stale-live" if proc_live else "stale"
    if row_status == "completed":
        return "checking" if has_open_pr else "done"
    if row_status in ("failed", "interrupted"):
        return "failed"
    return "live" if (recent or proc_live) else "stale"


def _session_rows(
    rows: list[dict[str, object]],
    issues: list[BoardIssue],
    live: set[str],
    *,
    now: datetime,
) -> list[SessionRow]:
    """Every delivery session on the durable log, oldest progress first.

    A row's own event recency decides live vs stale before the process table;
    the process table only promotes a stale view to ``stale-live`` when it
    names the issue, and never to live. The issue's title and open-PR flag
    come from the board when it was read, else from the row itself.
    """
    by_number = {issue.external_id: issue for issue in issues}
    result: list[SessionRow] = []
    for row in rows:
        session = _session_of(row, by_number, live, now=now)
        if session is not None:
            result.append(session)
    result.sort(key=lambda s: s.age if s.age is not None else float("inf"))
    return _dedupe(result)


def _session_of(
    row: dict[str, object],
    by_number: dict[str, BoardIssue],
    live: set[str],
    *,
    now: datetime,
) -> SessionRow | None:
    """One durable-log row as a watched session, or None when it is history or has no issue."""
    number = str(row.get("external_id") or _number_of(str(row.get("task_id") or "")))
    if not number:
        return None
    age = _age_since(row.get("data_updated_at"), now=now)
    recent = age is not None and age < status_door.STALE_AFTER.total_seconds()
    proc_live = number in live
    if not (proc_live or recent or _open_and_in_window(number, by_number, age)):
        # A row with no live process, no recent sign of life, and an issue
        # either closed on the board or last touched beyond the session
        # window is history, not a session an operator watches; it belongs
        # in status or the log, never here.
        return None
    issue = by_number.get(number)
    state = _session_state(
        proc_live=proc_live,
        recent=recent,
        row_status=str(row.get("status") or "running"),
        has_open_pr=bool(issue.has_open_pr) if issue is not None else False,
    )
    return SessionRow(
        number=number,
        title=_session_title(row, issue, number),
        state=state,
        age=age,
        fact=_progress_fact(row, state),
    )


def _open_and_in_window(number: str, open_issues: dict[str, BoardIssue], age: float | None) -> bool:
    """Whether the session's issue is open on the board and was touched within the session window."""
    return number in open_issues and age is not None and age < SESSION_WINDOW.total_seconds()


def _session_title(row: dict[str, object], issue: BoardIssue | None, number: str) -> str:
    """The board's title for the session's issue, else the row's own, else its number."""
    if issue is not None and issue.title:
        return issue.title
    return str(row.get("title") or number)


#: The signal order used to collapse several attempts of one issue into one
#: session: the strongest live signal wins, so a live row is never hidden by
#: the same issue's stale row in the trace (each attempt is one work-view row).
_SIGNAL = {"live": 0, "stale-live": 1, "checking": 2, "stale": 3, "failed": 4, "done": 5}


def _dedupe(sessions: list[SessionRow]) -> list[SessionRow]:
    """One session per issue number: the strongest signal's row wins."""
    kept: dict[str, SessionRow] = {}
    for row in sessions:
        current = kept.get(row.number)
        if current is None or _SIGNAL[row.state] < _SIGNAL[current.state]:
            kept[row.number] = row
    return sorted(kept.values(), key=lambda s: s.age if s.age is not None else float("inf"))


def _progress_fact(row: dict[str, object], state: str) -> str:
    """The factual line under a session: progress, or the reason it is stale."""
    if state in ("stale", "stale-live"):
        return "no event for hours, view stale" if state == "stale" else "stale view, live process"
    progress = row.get("last_verified_progress")
    text = str(progress) if progress else ""
    return cli_view.claimed(text) if (bool(row.get("progress_is_agent_reported")) and text) else text


def _number_of(task_id: str) -> str:
    """The GH number a ``t-GH-<n>`` task id stands for, or empty."""
    if task_id.startswith("t-GH-"):
        number = task_id.removeprefix("t-GH-")
        return number if number.isdigit() else ""
    return ""


@dataclass(frozen=True)
class HoldingClaim:
    """One file a dashboard/branch holds with no live process behind it."""

    holder: str  # the issue number or branch holding the claim
    issue_number: str
    files: frozenset[str]


def holding_claims(issues: list[BoardIssue], live: set[str]) -> list[HoldingClaim]:
    """The hanging-claim inventory: files held by an open PR/branch with no live process.

    A claim is an expected-file set a non-live open delivery holds through an
    open pull request or a branch — the work that *took* the file but is no
    longer visibly running, so nobody else can safely touch it. A holder whose
    issue still has a live process is working, not hanging, and is left out.
    """
    claims: list[HoldingClaim] = []
    for issue in issues:
        if issue.external_id in live:
            continue
        if not issue.has_open_pr and not issue.has_branch:
            continue
        files = status_door.expected_files(issue.body)
        if not files:
            continue
        holder = f"PR #{issue.external_id}" if issue.has_open_pr else f"branch #{issue.external_id}"
        claims.append(HoldingClaim(holder=holder, issue_number=issue.external_id, files=files))
    claims.sort(key=lambda c: int(c.issue_number) if c.issue_number.isdigit() else 0)
    return claims


@dataclass(frozen=True)
class NextPick:
    """What would be picked next, and the precise why when it cannot be."""

    number: str
    priority: int
    ready: bool
    why: str


def next_pick(issues: list[BoardIssue], live: set[str]) -> NextPick | None:
    """The next pick, or None when none is ready (each open issue names its cause).

    Reuses the selector's own eligibility for the "ready" decision and names
    the cause of every non-eligible open issue on the way, so "next" reads:
    the highest-priority ready delivery is named, or the one issue whose
    blocker bends the next pick is named with why it is held (a holding pull
    request or branch, an open dependency).
    """
    candidates = [issue for issue in issues if status_door.eligible(issue) is None]
    if candidates:
        chosen = status_door.select(issues, running_files=())
        if chosen is not None and any(issue.external_id == chosen.external_id for issue in candidates):
            return NextPick(
                number=chosen.external_id,
                priority=status_door.priority_of(chosen),
                ready=True,
                why=f"ready, priority {status_door.priority_of(chosen)}",
            )
    # Nothing ready: name the issue the loop would reach first and why it waits.
    ordered = sorted(
        issues,
        key=lambda i: (status_door.priority_of(i), int(i.external_id) if i.external_id.isdigit() else 0),
    )
    for issue in ordered:
        reason = status_door.eligible(issue)
        if reason is None:
            continue
        return NextPick(
            number=issue.external_id,
            priority=status_door.priority_of(issue),
            ready=False,
            why=_hold_why(issue, reason, live),
        )
    return None


def _hold_why(issue: BoardIssue, reason: str | None, live: set[str]) -> str:
    """The precise cause of a held pick: a holding PR/branch, or the base reason."""
    if issue.external_id in live:
        return "in flight (live session)"
    if issue.has_open_pr:
        return f"held by its own open PR #{issue.external_id}"
    if issue.has_branch:
        return f"held by its own branch (#{issue.external_id})"
    blockers = status_door.open_dependencies(issue)
    if blockers:
        return f"blocks on #{min(blockers, key=int)}, still open"
    return reason or "not marked ready"


@dataclass(frozen=True)
class ChainStatus:
    """The prio:1 dependency chain, in the order work must ship."""

    links: tuple[str, ...]  # delivery order: a dependency before what needs it
    open_links: tuple[str, ...]
    next_link: str | None
    state: str  # "moving" | "blocked" | "stuck"
    why: str


def _chain_links(issues: list[BoardIssue]) -> list[str]:
    """The open prio:1 dependency chain, dependency-first (no issue numbers hard-coded).

    Starts from every open ``prio:1`` delivery and walks each one's open
    ``## Depends on`` dependencies back to its root, so the chain is the
    board's own graph, and a link the operator merged drops out on its own.
    The chain is the union of the priority-one walks, ordered so a dependency
    precedes everything that waits on it.
    """
    prio1 = [
        issue
        for issue in issues
        if any(label.startswith("prio:1") for label in issue.labels) and "type:epic" not in issue.labels
    ]
    if not prio1:
        return []
    by_number = {issue.external_id: issue for issue in issues}
    open_numbers = {issue.external_id for issue in issues}
    ordered: list[str] = []

    def walk(number: str) -> None:
        if number in ordered:
            return
        issue = by_number.get(number)
        if issue is None:
            return
        for dep in sorted(status_door.open_dependencies(issue), key=int):
            if dep in open_numbers:
                walk(dep)
        if number not in ordered:
            ordered.append(number)

    for issue in sorted(prio1, key=lambda i: int(i.external_id)):
        walk(issue.external_id)
    return ordered


def chain_status(issues: list[BoardIssue], live: set[str], *, loop_running: bool) -> ChainStatus:
    """The chain's state: moving, blocked by a holder, or stuck with no loop."""
    links = _chain_links(issues)
    if not links:
        return ChainStatus(
            links=(),
            open_links=(),
            next_link=None,
            state="done",
            why="no open priority:1 chain",
        )
    begin = links[0]
    if not loop_running and begin not in live:
        return ChainStatus(
            links=tuple(links),
            open_links=tuple(links),
            next_link=begin,
            state="stuck",
            why="the loop is not running and nothing on the chain is live",
        )
    for number in links:
        issue = next((i for i in issues if i.external_id == number), None)
        if issue is None:
            continue
        if number in live:
            continue
        reason = status_door.eligible(issue)
        if reason is None:
            # The next dependency in delivery order is ready: the chain moves.
            return ChainStatus(
                links=tuple(links),
                open_links=tuple(links),
                next_link=number,
                state="moving",
                why=f"next is #{number}, ready to be picked",
            )
        return ChainStatus(
            links=tuple(links),
            open_links=tuple(links),
            next_link=number,
            state="blocked",
            why=f"#{number} waits: {_hold_why(issue, reason, live)}",
        )
    return ChainStatus(
        links=tuple(links),
        open_links=tuple(links),
        next_link=begin,
        state="moving",
        why=f"next is #{begin}, in flight or ready",
    )
