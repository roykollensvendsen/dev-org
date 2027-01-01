"""The ``next`` command: what would be picked next, and why (CLI-R21).

``next`` makes the checks the loop makes before a start (DEL-R33, DEL-R34)
and names what decided: ``why:`` says what decided the pick, and every
other open issue is counted once, on the line of its cause. ``when:`` says
when the pick would happen: at the next look while the loop runs, or when
the loop starts again while it does not.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from dev_org.core.board.loop import loop_handover
from dev_org.core.delivery.attempts import attempt_claim
from dev_org.entries.cli import cli_shell, cli_view, durable_store
from dev_org.foundation.state import forms
from dev_org.foundation.support import hub_repo
from dev_org.model.board import board as board_core
from dev_org.model.board import board_files
from dev_org.model.names.labels import READY_LABEL
from dev_org.service.board import stored_board_wiring
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    import argparse

    from dev_org.entries.commands.status.show_gather import IssueRecords
    from dev_org.model.board.board import BoardIssue
    from dev_org.service.board.stored_board_wiring import BoardRead

#: The labels that mark an issue as waiting on the operator.
NEEDS_YOU_LABELS = ("needs:human", "partial", "needs:split", "needs:decision")


def _now() -> datetime:
    """The moment the view is read, in local time."""
    return datetime.now().astimezone()


def _keep_quiet(_kind: str, _payload: dict[str, object]) -> None:
    """Record nothing: ``next`` changes nothing, so it leaves the loop's trace alone."""


def _board(repo: str) -> BoardRead:
    """Every open issue, as the loop's look reads it (BOARD-R39).

    When GitHub cannot be read the loop's own choice of stored copy decides,
    so ``next`` names what the loop would pick from that copy.
    """
    return stored_board_wiring.read_open_issues(repo, _keep_quiet)


def _store() -> IssueRecords | None:
    """The durable log, read-only, or None when it cannot be reached."""
    try:
        return durable_store.open_store(read_only=True)
    except Exception:  # noqa: BLE001 - any failure here is one answer: no log facts
        return None


def _issue_number(task_id: str, external_id: str | None) -> str | None:
    """The issue number a stored task stands for, when it stands for one."""
    if external_id and external_id.isdigit():
        return external_id
    if task_id.startswith("t-GH-"):
        number = task_id.removeprefix("t-GH-")
        if number.isdigit():
            return number
    return None


def _in_flight(issues: list[BoardIssue], store: IssueRecords | None) -> dict[str, BoardIssue]:
    """The issues whose attempt is in flight now, by issue number."""
    if store is None:
        return {}
    by_number = {issue.external_id: issue for issue in issues}
    in_flight: dict[str, BoardIssue] = {}
    for task in store.all_tasks():
        number = _issue_number(task.id, task.external_id)
        if number is None or number not in by_number:
            continue
        for attempt in store.attempts_for_task(task.id):
            if attempt.status == "running" and attempt.ended_at is None:
                in_flight[number] = by_number[number]
    return in_flight


def _with_open_prs(issues: list[BoardIssue], running: dict[str, BoardIssue]) -> dict[str, BoardIssue]:
    """The running deliveries, and those whose pull request is still open.

    The loop starts nothing that shares a file with an open pull request
    either, so its issue holds files just as a running attempt does.
    """
    return running | {issue.external_id: issue for issue in issues if issue.has_open_pr}


def _running_loop() -> bool:
    """Whether a live loop now holds the picking lease, so one is running and picks."""
    return loop_handover.holder() is not None


def _loop_state(*, board_ok: bool) -> cli_view.Loop:
    """What the loop is doing: the same reading ``status`` makes."""
    if not board_ok:
        return cli_view.Loop(state="paused", at=_now(), cause="the board cannot be reached")
    if loop_control.STOP_MARKER.exists():
        # A stop marker usually means the loop is stopped. But a loop that is
        # draining releases its picking lease so the new loop can claim it at
        # once, and a stop marker still present at that moment names a loop
        # that is handing over to one that already runs (t-GH-1200). When a
        # live loop holds the lease, the pick happens at that loop's next
        # look, so read the loop as running rather than stopped.
        if _running_loop():
            return cli_view.Loop(state="running")
        return cli_view.Loop(state="stopped", at=_now())
    return cli_view.Loop(state="running")


def _ready_candidates(issues: list[BoardIssue], running: dict[str, BoardIssue]) -> list[BoardIssue]:
    """The issues the loop would consider, with the interference gate applied.

    The loop's checks before a start are the selector's: the issue is marked
    ready, waits on no open dependency, lists its files, has no open PR or
    branch, and its files do not overlap a delivery in flight (DEL-R33).
    """
    occupied = [board_files.lane_files(issue) for issue in running.values()]
    candidates = []
    for issue in issues:
        if board_core.eligible(issue) is not None:
            continue
        mine = board_files.expected_files(issue.body)
        if any(mine & used for used in occupied if used):
            continue
        candidates.append(issue)
    return candidates


def _has_priority(issue: BoardIssue) -> bool:
    """Whether the issue carries a ``prio:N`` label; absent priority comes last."""
    return any(label.startswith("prio:") for label in issue.labels)


def _band(issue: BoardIssue) -> str:
    """The issue's priority in words: ``priority 3``, or ``no priority``."""
    return f"priority {board_core.priority_of(issue)}" if _has_priority(issue) else "no priority"


def _why(chosen: BoardIssue, candidates: list[BoardIssue]) -> str:
    """What decided the pick, in the words of CLI-R21 and CLI-E3."""
    priority = board_core.priority_of(chosen)
    band = _band(chosen)
    if len(candidates) == 1:
        return f"the only ready issue ({band})"
    others = [board_core.priority_of(i) for i in candidates if i.external_id != chosen.external_id]
    if others and priority < min(others):
        return f"highest {band} of {len(candidates)} ready issues"
    tied = sum(1 for issue in candidates if board_core.priority_of(issue) == priority)
    return f"lowest number of {tied} ready issues with {band}"


def _when(loop: cli_view.Loop) -> str:
    """When the pick would happen: at the next look, or when the loop starts."""
    if loop.state == "running":
        return "at the next look, within 60s"
    return "when the loop starts again"


def _waits_on_runner(issue: BoardIssue, running: dict[str, BoardIssue]) -> str | None:
    """The in-flight delivery whose lane files overlap this issue's, if any.

    A ready issue is held back when a delivery in flight holds one of its
    files (DEL-R15), so it waits for that delivery rather than for the
    operator. The lowest-numbered overlapping delivery is named, so the
    answer is the same on every run.
    """
    mine = board_files.expected_files(issue.body)
    for number in sorted(running, key=int):
        if mine & board_files.lane_files(running[number]):
            return number
    return None


def _waiting_reason(issue: BoardIssue, running: dict[str, BoardIssue]) -> str | None:
    """Why a waiting issue waits, or None when it is not waiting.

    A waiting issue names what it waits on: the open dependency furthest
    behind it, the delivery in flight that holds one of its files, or the
    readiness it lacks. An issue the loop could start now waits on none of
    these, so this returns None.
    """
    number = issue.external_id
    blockers = board_core.open_dependencies(issue)
    if blockers:
        return f"#{number} for #{min(blockers, key=int)}"
    runner = _waits_on_runner(issue, running)
    if runner is not None:
        return f"#{number}, shares files with #{runner}"
    if READY_LABEL not in issue.labels or not board_files.has_expected_files(issue.body):
        return f"#{number}"
    held = board_core.eligible(issue)
    return None if held is None else f"#{number}, {held}"


def _outside_held(issues: list[BoardIssue]) -> dict[str, str]:
    """The open issues a live attempt outside the running loop claims, to its claim (BOARD-R48).

    The loop's own lanes run in the process that holds the picking lease, so
    their claims are left out, as the loop leaves them out.
    """
    claimed = attempt_claim.outside_holders(forms.claims_dir(), own_pid=loop_handover.holder())
    return {issue.external_id: claimed[issue.external_id] for issue in issues if issue.external_id in claimed}


def _claimed(issues: list[BoardIssue], held: dict[str, str]) -> dict[str, BoardIssue]:
    """The claimed issues, whose files are taken as the loop takes them (issue #5438)."""
    return {issue.external_id: issue for issue in issues if issue.external_id in held}


def _cause_of(issue: BoardIssue, running: dict[str, BoardIssue], held: dict[str, str]) -> tuple[str, str]:
    """The cause one issue stands under, and its place in that line.

    Only a label that asks the owner puts an issue under ``need you``. A
    ready issue that another one was picked ahead of waits for its turn. An
    issue an outside session claims waits with the loop's own reason.
    """
    number = issue.external_id
    if "type:epic" in issue.labels:
        return "epic", f"#{number}"
    if (claim := board_core.held_reason(issue, held)) is not None:
        return "waiting", f"#{number}, {claim}"
    if number in running or issue.has_open_pr:
        return "in flight", f"#{number}"
    if any(label in issue.labels for label in NEEDS_YOU_LABELS):
        return "need you", f"#{number}"
    reason = _waiting_reason(issue, running)
    return "waiting", reason if reason is not None else f"#{number} for its turn"


_CAUSE_LINES = (
    ("in flight", "in flight"),
    ("waiting", "waiting"),
    ("need you", "need you"),
    ("epic", "epic"),
)


def _causes(
    issues: list[BoardIssue], chosen: BoardIssue | None, running: dict[str, BoardIssue], held: dict[str, str]
) -> list[str]:
    """Every other open issue, counted once, on the line of its cause (CLI-R21)."""
    groups: dict[str, list[str]] = {name: [] for name, _ in _CAUSE_LINES}
    for issue in issues:
        if chosen is not None and issue.external_id == chosen.external_id:
            continue
        cause, text = _cause_of(issue, running, held)
        groups[cause].append(text)
    lines: list[str] = []
    for key, word in _CAUSE_LINES:
        listed = groups[key]
        if not listed:
            continue
        if key == "epic":
            verb = "collects" if len(listed) == 1 else "collect"
            lines.append(f"  {len(listed)} {word}        {' '.join(listed)} {verb} the others")
        else:
            lines.append(f"  {len(listed)} {word:<12}{' '.join(listed)}")
    return lines


def _soonest(issues: list[BoardIssue]) -> str:
    """The waiting issue whose blocker is furthest on, or ``none`` (CLI-R21).

    "Furthest on" is the waiting issue that waits on the fewest other open
    issues and, among those, the lowest-numbered: the oldest wait, which
    the loop reaches first when its blocker clears.
    """
    blocked = [
        issue for issue in issues if board_core.open_dependencies(issue) and "type:epic" not in issue.labels
    ]
    if not blocked:
        return "none"
    chosen = min(
        blocked, key=lambda issue: (len(board_core.open_dependencies(issue)), int(issue.external_id))
    )
    return f"#{chosen.external_id} when #{min(board_core.open_dependencies(chosen), key=int)} is delivered"


def _read_board(repo: str) -> BoardRead:
    """The open issues, or the shell's error when neither GitHub nor a trusted copy can be read."""
    try:
        return _board(repo)
    except Exception as error:
        raise cli_shell.unreachable(
            "the board cannot be read", why=str(error), next_step="dev-org status"
        ) from error


def _source_line(repo: str, board: BoardRead, now: datetime) -> str:
    """What was read and when; from a stored copy, also when that copy was made."""
    if board.stored_at is None:
        return cli_view.read_line(repo, now)
    made = cli_view.moment_short(board.stored_at, now=now)
    return cli_view.read_line(f"{repo} from the stored copy of the tasks made {made}", now)


def _choose(
    issues: list[BoardIssue], running: dict[str, BoardIssue], candidates: list[BoardIssue]
) -> BoardIssue | None:
    """The issue the loop would start, when it is one of the ready candidates."""
    chosen = board_core.select(
        issues,
        running_files=[
            board_files.held_files(board_files.lane_files(issue), holder=issue.external_id)
            for issue in running.values()
        ],
    )
    if chosen is None or all(issue.external_id != chosen.external_id for issue in candidates):
        return None
    return chosen


def _nothing_ready_lines(issues: list[BoardIssue], read: str) -> list[str]:
    """The answer when no issue can start: the soonest one, or an empty board."""
    reason = f"soonest: {_soonest(issues)}" if issues else "no open issues"
    return ["nothing is ready", read, "", reason]


def _chosen_lines(chosen: BoardIssue, candidates: list[BoardIssue], read: str) -> list[str]:
    """The answer when an issue is picked: which one, why and when."""
    use_ascii = cli_view.ascii_marks()
    mark = cli_view.mark("ready", ascii_marks=use_ascii)
    title = cli_view.cut(chosen.title, max(cli_view.view_width() - 4, 1), ascii_marks=use_ascii)
    band = f", {_band(chosen)}" if _has_priority(chosen) else ""
    return [
        f"next is #{chosen.external_id}",
        read,
        "",
        f"{mark} #{chosen.external_id} {title}",
        f"  ready{band}, next to be picked",
        f"  why: {_why(chosen, candidates)}",
        f"  when: {_when(_loop_state(board_ok=True))}",
    ]


def _other_lines(
    issues: list[BoardIssue], chosen: BoardIssue | None, running: dict[str, BoardIssue], held: dict[str, str]
) -> list[str]:
    """How many other issues are open, and the cause each stands under."""
    count = len(issues) - (chosen is not None)
    if not count:
        return []
    plural = "s" if count != 1 else ""
    return ["", f"the other {count} open issue{plural}", *_causes(issues, chosen, running, held)]


#: The source ``next`` names when the durable log cannot be read, in the words of ``status``.
_LOG_LOST = "the durable log cannot be read"

#: What the banner says of the answer below it when the log is down.
_LOG_LOST_NOTE = "the checks that need the log read unknown below; the pick comes from the board alone"


def _log_down_lines(answer: list[str], now: datetime) -> list[str]:
    """The answer opened as ``status`` opens it when the log cannot be read (CLI-R18).

    Line 1 carries the alarm of CLI-R9, the read line is followed by the
    log's header lines of CLI-R17 and the degraded banner, and the check
    the log alone can answer, overlap with a running delivery, reads
    ``unknown since HH:MM`` rather than passing silently (BOX-R6).
    """
    head, read, *rest = answer
    lost = cli_view.Source(name="log", state=cli_view.SourceState.UNREACHABLE, since=now, reason=_LOG_LOST)
    return [
        dict(cli_view.ALARMS)["log down"] + head,
        read,
        *cli_view.source_lines(lost, now=now),
        *cli_view.degraded_log_banner(note=_LOG_LOST_NOTE),
        *rest,
        f"  overlap with a running delivery: {cli_view.unknown(now)}",
    ]


def next_cmd(args: argparse.Namespace) -> int:
    """Name what would be picked next, and why (CLI-R21).

    ``dev-org next`` makes the checks the loop makes before a start and
    names the issue it would pick, with ``why:`` saying what decided and
    ``when:`` saying when. Every other open issue is counted once, on the
    line of its cause. When nothing is ready it says so and names the
    waiting issue whose blocker is furthest on; with no open issue at all
    it says ``no open issues``. It changes nothing and exits 0; when the
    durable log cannot be read it still answers from the board, opens with
    the alarm ``status`` shows, and exits 3 (CLI-R18).
    """
    now = _now()
    repo = str(getattr(args, "repo", None) or hub_repo.hub_repository())
    board = _read_board(repo)
    issues = board.issues
    store = _store()
    held = _outside_held(issues)
    free = [issue for issue in issues if issue.external_id not in held]
    running = _with_open_prs(issues, _in_flight(issues, store)) | _claimed(issues, held)
    candidates = _ready_candidates(free, running)
    chosen = _choose(free, running, candidates)
    read = _source_line(repo, board, now)
    answer = _chosen_lines(chosen, candidates, read) if chosen else _nothing_ready_lines(issues, read)
    if store is None:
        answer = _log_down_lines(answer, now)
    for line in [*answer, *_other_lines(issues, chosen, running, held)]:
        cli_shell.result(line)
    return 3 if store is None else 0


__all__ = ["next_cmd"]
