"""The ``health`` command: one screen answers the tilsyn's agenda (CLI-R24).

The 2-hourly watch used to grep raw ``follow.jsonl`` with python one-liners
to answer five questions. ``dev-org health`` answers all five on one screen,
read-only, in the visual language the other views share (CLI-R14-CLI-R20):

1. **sessions** — which `t-GH-*` is live and which is a stale view, with a
   stale view that still has a live delivery process named as such.
2. **next** — what the loop would pick, and the precise why (holding pull
   request, branch, dependency) when it cannot.
3. **holds** — files held by open pull requests or branches with no live
   process, the hanging-claim inventory.
4. **chain** — the highest-priority dependency chain: which links are open,
   which is next, and whether the chain is moving or blocked and by whom.
5. **last** — the last real event per session, its age from the durable log,
   consolidated.

Alongside the five, and read from the watch's own heartbeat file, the screen
answers *when the watch's merge pass last ran* and whether it is silent past
the bound (a silent pass is a fault the watch restarts on, issue #580) — the
tilsyn's "when did the merge pass last run?" from one command or one file.

Green = working as intended; amber = attention (a stale view, a waiting
pick, a chain held); red = broken (a blocked loop, a failed session, a
chain or hand that cannot move). Colour and the unicode marks appear only
on a terminal without ``NO_COLOR``; through a pipe the same view uses the
ASCII marks and no escape codes (CLI-R15, CLI-R5).

The facts come from the board, the durable log and the process table through
the seams below, so the view reads them the same way in production and in a
test; the words come from :mod:`dev_org.cli_view`, the vocabulary every view
shares. The live-vs-stale decision reuses the delivery process tags the night
blockage script searches for, so the two agree on what "live" means.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org import cli_shell, cli_view, service
from dev_org.core import board as board_core
from dev_org.core.work_view import STALE_AFTER
from dev_org.core.work_view import WorkView as _WorkView

if TYPE_CHECKING:
    import argparse

    from dev_org.core.board import BoardIssue

#: The repository the command reads, as ``status`` and ``next`` name it.
REPO = "roykollensvendsen/dev-org"

#: A session whose last real event is older than this is a stale view; a
#: stale view with a live process names that process (the work view's own
#: freshness window, so the command and the work view agree on "stale").
STALE_AFTER_VIEW = STALE_AFTER

#: A delivery that ended longer than this ago is history, not a session the
#: tilsyn watches: only an in-flight run, or one that ended within this
#: window (a pull request still checking, a failure today), is a "session".
SESSION_WINDOW = timedelta(hours=6)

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
    return service._fetch_open_issues(repo)


def _trace_rows() -> list[dict[str, object]]:
    """The durable-log work rows.

    Reads the same ``follow.jsonl`` the watch and the blockage script read,
    into an in-memory store, and takes the work view over it (issue #112):
    one row per delivery run, with its status, its last real event's age and
    the engine's own last reported progress. An unreadable or absent trace
    yields no rows, never a fabricated answer.
    """
    store = service.InMemoryStore()
    trace = service.CONFIG_DIR / "follow.jsonl"
    service._load_trace(trace, store)
    return _WorkView(store=store, now=datetime.now(UTC)).snapshot()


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
    blocked = service.CONFIG_DIR / "BLOCKED.md"
    return str(blocked) if blocked.exists() else None


#: The watch's merge-pass heartbeat (scripts/night-watch.sh writes one field
#: per line into ``night-watch-heartbeat`` after every merge pass, the twin of
#: ``loop-code-state``). Health and the tilsyn read the same file, so "when did
#: the watch's merge pass last run?" is one command or one file (issue #580 AC3).
MERGE_PASS_HEARTBEAT = service.CONFIG_DIR / "night-watch-heartbeat"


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

    def age_of(record: dict[str, object]) -> float | None:
        occurred = record.get("occurred_at")
        if not isinstance(occurred, str):
            return None
        try:
            moment = datetime.fromisoformat(occurred)
        except ValueError:
            return None
        return max((now - moment.astimezone()).total_seconds(), 0.0)

    newest: tuple[float | None, Refusal] | None = None
    for record in records:
        if record.get("event_type") != "loop.failed":
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict):
            continue
        why = payload.get("why")
        nxt = payload.get("next")
        if not isinstance(why, str) or not isinstance(nxt, str):
            continue  # not a carried refusal (no full diagnosis)
        refusal = Refusal(
            external_id=str(payload.get("external_id") or ""),
            error=str(payload.get("error") or "the delivery was refused"),
            why=why,
            next=nxt,
            age=age_of(record),
        )
        if newest is None or _older_or_unknown(newest[0], refusal.age):
            newest = (refusal.age, refusal)
    return newest[1] if newest is not None else None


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
    path = MERGE_PASS_HEARTBEAT
    last: float | None = None
    longest_call_s = 0
    longest_call = ""
    silent_bound = 900  # the watch's MERGE_SILENT_AFTER_S default, until the pass names it
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        text = ""
    for line in text.splitlines():
        if line.startswith("last_pass_ts="):
            raw = line.split("=", 1)[1].strip()
            try:
                last = float(raw)
            except ValueError:
                last = None
        elif line.startswith("silent_bound_s="):
            raw = line.split("=", 1)[1].strip()
            try:
                silent_bound = int(raw)
            except ValueError:
                silent_bound = 900
        elif line.startswith("longest_call_s="):
            raw = line.split("=", 1)[1].strip()
            try:
                longest_call_s = int(float(raw))
            except ValueError:
                longest_call_s = 0
        elif line.startswith("longest_call="):
            longest_call = line.split("=", 1)[1].strip()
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
        number = str(row.get("external_id") or _number_of(str(row.get("task_id") or "")))
        if not number:
            continue
        row_status = str(row.get("status") or "running")
        updated = row.get("data_updated_at")
        age: float | None = None
        if isinstance(updated, str):
            try:
                moment = datetime.fromisoformat(updated)
            except ValueError:
                moment = None
            if moment is not None:
                age = max((now - moment.astimezone()).total_seconds(), 0.0)
        recent = age is not None and age < STALE_AFTER.total_seconds()
        proc_live = number in live
        open_numbers = {issue.external_id for issue in issues}
        delivered_within_window = age is not None and age < SESSION_WINDOW.total_seconds()
        if not (proc_live or recent or (number in open_numbers and delivered_within_window)):
            # A row with no live process, no recent sign of life, and an issue
            # either closed on the board or last touched beyond the session
            # window is history, not a session an operator watches; it belongs
            # in status or the log, never here.
            continue
        issue = by_number.get(number)
        has_open_pr = bool(issue.has_open_pr) if issue is not None else False
        state = _session_state(
            proc_live=proc_live,
            recent=recent,
            row_status=row_status,
            has_open_pr=has_open_pr,
        )
        title = str(row.get("title") or number)
        if issue is not None and issue.title:
            title = issue.title
        result.append(
            SessionRow(
                number=number,
                title=title,
                state=state,
                age=age,
                fact=_progress_fact(row, state),
            )
        )
    result.sort(key=lambda s: s.age if s.age is not None else float("inf"))
    return _dedupe(result)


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
        files = board_core.expected_files(issue.body)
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
    candidates = [issue for issue in issues if board_core.eligible(issue) is None]
    if candidates:
        chosen = board_core.select(issues, running_files=())
        if chosen is not None and any(issue.external_id == chosen.external_id for issue in candidates):
            return NextPick(
                number=chosen.external_id,
                priority=board_core.priority_of(chosen),
                ready=True,
                why=f"ready, priority {board_core.priority_of(chosen)}",
            )
    # Nothing ready: name the issue the loop would reach first and why it waits.
    ordered = sorted(
        issues,
        key=lambda i: (board_core.priority_of(i), int(i.external_id) if i.external_id.isdigit() else 0),
    )
    for issue in ordered:
        reason = board_core.eligible(issue)
        if reason is None:
            continue
        return NextPick(
            number=issue.external_id,
            priority=board_core.priority_of(issue),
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
    blockers = board_core.open_dependencies(issue)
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
        for dep in sorted(board_core.open_dependencies(issue), key=int):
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
        reason = board_core.eligible(issue)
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


# --------------------------------------------------------------------------
# The render
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class _Style:
    """What the view is drawn with: width, the ASCII marks, and whether colour."""

    width: int
    ascii_marks: bool
    colour: bool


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
    when = cli_view.date(datetime.fromtimestamp(merge.last_ts, tz=now.tzinfo))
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


def render(  # noqa: PLR0913 - one keyword per fact the one screen holds
    *,
    sessions: list[SessionRow],
    issues: list[BoardIssue],
    live: set[str],
    loop_running: bool,
    board_ok: bool,
    blocked: str | None,
    repo: str,
    now: datetime,
    style: _Style,
    merge: MergePass | None = None,
    refusal: Refusal | None = None,
) -> list[str]:
    """The whole one-screen report, in the five rows the tilsyn asks."""
    next_item = next_pick(issues, live)
    holds = holding_claims(issues, live)
    chain = chain_status(issues, live, loop_running=loop_running)
    broken = [s for s in sessions if s.state == "failed"]

    lines: list[str] = []
    # Line 1: the first alarm that holds, then the count that needs the operator.
    alarm = _alarm(
        loop_running=loop_running,
        blocked=blocked is not None,
        holds=len(holds),
        broken=len(broken),
        merge_silent=bool(merge is not None and merge.silent),
    )
    lines.append(_styled(alarm, "red", style))
    lines.append(cli_view.read_line(repo, now))
    board_state = cli_view.SourceState.OK if board_ok else cli_view.SourceState.UNREACHABLE
    head_sources = [cli_view.Source(name="board", state=board_state, read_at=now if board_ok else None)]
    wait_loop = cli_view.Loop(state="running" if loop_running else "stopped", at=now)
    lines.extend(cli_view.header(wait_loop, head_sources, now=now))
    lines.append("")

    # 1. Sessions.
    lines.append(f"sessions  {_sessions_heading(sessions)}")
    shown = sessions[:MAX_SESSIONS]
    for row in shown:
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
    lines.append("")

    # 2. Next.
    if next_item is None:
        lines.append("next   nothing is ready")
    else:
        lines.append(f"next   #{next_item.number} (prio {next_item.priority}) {next_item.why}")
    lines.append("")

    # 3. Holding claims.
    if holds:
        lines.append(f"holds  {len(holds)} open claim(s) with no live process")
        for claim in holds[:MAX_CLAIMS]:
            files = ", ".join(sorted(claim.files))
            lines.append(f"  {claim.holder} holds: {files}")
        if len(holds) > MAX_CLAIMS:
            lines.append(f"  ... and {len(holds) - MAX_CLAIMS} more holding claim(s)")
    else:
        lines.append("holds  none")
    lines.append("")

    # 4. Chain.
    lines.extend(_chain_line(chain, style))
    lines.append("")

    # 4b. The watch's merge pass: when it last ran, and whether it is silent.
    # This is the answer to the tilsyn's "when did the watch's merge pass last
    # run?" from one command (issue #580 AC3). A silent pass with work to merge
    # is the fault the watch itself restarts on; the longest bounded child call
    # names the hung call that would otherwise stall the cycle invisibly (AC4).
    lines.extend(_merge_lines(merge, now, style))
    if merge is not None:
        lines.append("")

    # 5. Last real event, consolidated, then the most recent refused delivery.
    lines.extend(_last_lines(sessions, refusal, style))
    return lines


def _last_lines(sessions: list[SessionRow], refusal: Refusal | None, style: _Style) -> list[str]:
    """The consolidated last-event lines, then the most recent refusal's.

    Shows every session's newest real event by its age, then — when there is
    one — the most recent refused delivery with its why and next step
    (t-GH-615), so an operator who runs the view after a quiet night sees the
    cause, not a vanished log line.
    """
    lines = ["last   every session's newest real event:"]
    for row in sessions:
        age = cli_view.age(row.age) if row.age is not None else "no event"
        lines.append(f"  #{row.number} {age}")
    lines.extend(_refusal_lines(refusal, style))
    return lines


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


def health(args: argparse.Namespace) -> int:
    """One screen answers the tilsyn's agenda: sessions, next, holds, chain, last.

    ``dev-org health`` reads the board, the durable log and the process table
    read-only and prints a single screen: which delivery sessions are live and
    which are stale views, what the loop would pick next and why, which open
    claims hang with no live process, the state of the priority-1 dependency
    chain, and the consolidated last real event per session. Green is working,
    amber is attention, red is broken; colour and the unicode marks appear only
    on a terminal without ``NO_COLOR``, and a pipe gets the ASCII marks and no
    escape codes. It changes nothing.
    """
    del args
    now = _now()
    try:
        issues = _board(REPO)
        board_ok = True
    except Exception:  # noqa: BLE001 - a lost board is one answer: the report names it
        issues, board_ok = [], False
    rows = _trace_rows()
    live = _live_issues()
    loop_running = _loop_running()
    blocked = _blocked()
    style = _Style(
        width=cli_view.view_width(),
        ascii_marks=cli_view.ascii_marks(),
        colour=cli_view.colour_allowed(),
    )
    sessions = _session_rows(rows, issues, live, now=now)
    merge = _merge_pass_heartbeat(now=now)
    # The most recent refused delivery, read from the same trace the sessions
    # come from (t-GH-615): a refused delivery journals its why and next step
    # on the trace, and the health view surfaces the newest one so an operator
    # who runs ``dev-org health`` after a quiet night sees the cause.
    records = service._read_trace_records(service.CONFIG_DIR / "follow.jsonl")
    refusal = last_refusal(records, now=now)
    report = render(
        sessions=sessions,
        issues=issues,
        live=live,
        loop_running=loop_running,
        board_ok=board_ok,
        blocked=blocked,
        repo=REPO,
        now=now,
        style=style,
        merge=merge,
        refusal=refusal,
    )
    for line in report:
        cli_shell.result(line)
    return int(cli_shell.Exit.OK)


__all__ = [
    "ChainStatus",
    "HoldingClaim",
    "MergePass",
    "NextPick",
    "Refusal",
    "SessionRow",
    "chain_status",
    "health",
    "holding_claims",
    "last_refusal",
    "next_pick",
    "render",
]
