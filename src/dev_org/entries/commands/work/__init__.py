"""The ``work`` command: pick the next clear issue and deliver it."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import BoardLoop, CheckoutStaleError, HubPause, holding_label_writes
from dev_org.core.delivery.attempts.delivery_door import (
    DEFAULT_OPEN_PR_LIMIT,
    CopyRecorder,
    DeliveryError,
    GraphKeeper,
    LaneRoom,
    LimitsError,
    MainWatchGateway,
    MainWatchStep,
    comparing,
    default_workspace,
    journalled_red,
    lanes_line,
    loop_handover,
    parse_open_pr_limit,
    pick,
    ready_on_ci_round,
    restart_handoff,
    sweep_old_pytest_runs,
    sweep_old_trace_copies,
    waiting_for_main,
)
from dev_org.core.observe.flow.flow import rate as flow_rate
from dev_org.entries.cli import backlog, cli_shell, dry_run, durable_store, engine_label
from dev_org.entries.commands import ready_check, upgrade, wiring
from dev_org.entries.commands.diagnose import diagnosis_wiring
from dev_org.entries.commands.flow import flow_lessons
from dev_org.entries.commands.merge import merge_step_wiring
from dev_org.entries.commands.quality import coupling_wiring
from dev_org.entries.commands.work import (
    engine_lanes_wiring,
    evidence_split,
    loop_drain,
    loop_stop_reason,
    node_work_wiring,
    quiet_wiring,
    refill_wiring,
    repeat_wiring,
    retry_wiring,
    shared_failure_wiring,
)
from dev_org.entries.commands.work.already_on_main import already_on_main
from dev_org.entries.commands.work.work_groom import idle_groom_step
from dev_org.foundation.state import forms
from dev_org.service import settings
from dev_org.service.board import stored_board_wiring, stuck_pr_wiring
from dev_org.service.delivery import delivery_wiring, delivery_work_wiring, engine_choice, engine_facts
from dev_org.service.hosts import board_wiring, hub_store
from dev_org.service.journal.sinks import loop_journal
from dev_org.service.loop import checkout_staleness, loop_control, loop_events, service
from dev_org.service.loop.loop_control import install_copy
from dev_org.service.loop.loop_control.checks_pause import ChecksPauseFile
from dev_org.service.loop.loop_control.machine_room import (
    InFlight,
    low_disk_check,
    machine_full_check,
    with_draining,
)
from dev_org.service.loop.loop_control.machine_room import places as machine_places
from dev_org.service.loop.loop_control.refusal_pause import RefusalPauseFile
from dev_org.service.loop.loop_wiring import escalation as loop_escalation
from dev_org.service.loop.loop_wiring import handback as loop_handback
from dev_org.service.loop.loop_wiring import kept_partial as loop_kept_partial
from dev_org.service.loop.loop_wiring import main_mend as loop_main_mend
from dev_org.service.loop.loop_wiring import merge_gateway
from dev_org.service.loop.loop_wiring import merge_pass as loop_merge_pass
from dev_org.service.loop.loop_wiring import refill_step as loop_refill
from dev_org.service.loop.loop_wiring import stall_facts as loop_stall_facts
from dev_org.service.loop.loop_wiring import task_mirror as loop_task_mirror
from dev_org.service.loop.loop_wiring import tmux as loop_tmux
from dev_org.service.loop.loop_wiring.flow_watch import (
    daily_losses_watch,
    daily_set_aside_watch,
    fix_effect_watch,
    ready_blocker_watch,
    rework_relief,
    same_test_watches,
    silent_rule_watch,
    split_lift_watch,
    stale_quality_watch,
    stopped_count_watch,
    timed_split_hold_watch,
)
from dev_org.service.loop.loop_wiring.groom_split import split_hold_watch
from dev_org.service.loop.loop_wiring.self_questions import self_questions_watch
from dev_org.service.loop.loop_wiring.stopped_step import attempt_forgiver

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.delivery.attempts.delivery_door import Limits, MergeTimer, Places
    from dev_org.foundation.state.pg.pg_store import PostgresStore

    type Sink = Callable[[str, dict[str, object]], None]
    type Fetch = Callable[[], list[service.BoardIssue]]


def disk_has_room() -> bool:
    """Clean dead attempts' scratch, and say whether the loop may start.

    At start the loop removes scratch a dead attempt left behind, and pauses
    instead of starting if the work folder's disk or /tmp is too full
    (t-GH-823 AC2/AC3): the engine starts and the checks write under the
    work folder, so a full mount must stop work before it spends a budget.
    """
    delivery_wiring.loop_startup_cleanup()
    # Test runs older than three hours leave the temporary disk too (issues #1882, #3437).
    swept = sweep_old_pytest_runs()
    copies, copied = sweep_old_trace_copies()
    runs, freed = swept.removed + copies, swept.freed_bytes + copied
    if runs:
        sys.stdout.write(f"dev-org work: removed {runs} old test folders, {freed // 1024**2} MB\n")
    pause = delivery_wiring.loop_disk_pause_reason()
    if pause is not None:
        print(f"dev-org work: {pause}")  # noqa: T201
        return False
    return True


def _ready_limits() -> Limits | None:
    """The settings' loop limits, or None when the loop must not start.

    A disk too full to start on (t-GH-823) and a bad settings file (DEL-R11,
    AC2) both stop the loop before the first look, each with its reason.
    """
    if not disk_has_room():
        return None
    try:
        return settings.load_limits()
    except LimitsError as error:
        print(f"dev-org work: {error}")  # noqa: T201
        return None


def _open_pr_limit() -> int:
    """The settings' ``[flow] open_pr_limit`` (issue #4671); a file or value it cannot read keeps 12."""
    try:
        return parse_open_pr_limit(settings.PROJECT_SETTINGS_FILE.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return DEFAULT_OPEN_PR_LIMIT


def _today() -> str:
    """Today's date on this machine, the day a Claude Code attempt counts on."""
    return datetime.now().astimezone().date().isoformat()


def choose_lane_engine(
    args: argparse.Namespace,
    issue: service.BoardIssue,
    *,
    on_event: Callable[[str, dict[str, object]], None],
    today: str | None = None,
) -> argparse.Namespace:
    """A copy of the arguments with this issue's engine, its choice traced.

    The trace's ``loop.engine_chosen`` names the engine and why it was chosen,
    including when the Claude Code cap sent the issue back to the configured one.
    """
    choice = engine_choice.loop_engine_choice(
        issue=str(issue.external_id),
        labels=issue.labels,
        configured=engine_facts.configured_engine(args, settings.project_settings()),
        ledger=engine_facts.engine_attempts_ledger(),
        cap=engine_facts.claude_code_attempts_per_day(settings.claude_code_settings()),
        today=today or _today(),
    )
    on_event(
        "loop.engine_chosen",
        {"external_id": issue.external_id, "title": issue.title, "engine": choice.engine, "why": choice.why},
    )
    return argparse.Namespace(**{**vars(args), "engine": choice.engine, "claude_model": choice.model})


def deliver_on_chosen_engine(
    args: argparse.Namespace,
    issue: service.BoardIssue,
    *,
    on_event: Callable[[str, dict[str, object]], None],
    today: str | None = None,
    engine: str | None = None,
) -> object:
    """Deliver one issue on the engine chosen for it, and keep how it ended.

    The loop's ``loop.delivered`` names the pull request when one was opened
    (t-GH-851 AC3), so this returns the runner's result when there is one,
    else its exit code. The ending goes to the engine ledger, where the next
    choice for this issue and the daily Claude Code count read it (t-GH-941).
    """
    holder: list[object] = []

    def _capture(result: dict[str, object]) -> None:
        holder.append(result)

    day = today or _today()
    # Lanes run at once, each on its own copy of the arguments (issue #2545).
    lane_args = (
        choose_lane_engine(args, issue, on_event=on_event, today=day)
        if engine is None
        else engine_lanes_wiring.lane_args(args, issue, engine, on_event)
    )
    external_id = f"GH-{issue.external_id}"
    code = delivery_wiring._run_delivery(lane_args, external_id=external_id, _delivered=_capture)
    outcome = holder[0] if holder else code
    engine_facts.record_engine_attempt(
        engine_facts.engine_attempts_ledger(),
        issue=str(issue.external_id),
        engine=str(lane_args.engine),
        outcome=engine_choice.attempt_ending(outcome),
        **engine_choice.ledger_fields(lane_args, day),
    )
    return outcome


#: The trace lifecycle markers that put a delivery's engine session to rest
#: (t-GH-878). A delivery is "still writing code" while its own marker in the
#: shared follow trace is still open (``session.started``/``loop.picked``); a
#: closed one means the engine has returned and the delivery has only its local
#: checks or its push left, which a graceful restart adopts through the new
#: loop rather than waiting for (issue #406 and the durable lease protect it).
#: Mirrors the fatal-lifecycle reading in :func:`live_sessions.live_engine_session_from_trace`.
_RESTART_CLOSE_MARKERS = frozenset({"session.ended", "loop.delivered", "loop.failed", "delivery.finished"})


def _groom_board(repo: str) -> merge_gateway.GitHubBoard:
    """The GitHub adapter the idle lane writes its proposals on."""
    adapter = merge_gateway.merge_adapter(repo)
    if adapter is None:
        msg = "the GitHub App id or key is missing"
        raise RuntimeError(msg)
    return adapter


def _pr_gateway(repo: str) -> object:
    """The live GitHub adapter the ready-on-CI look asks about a draft's checks."""
    return merge_gateway.board_adapter(repo)


def main_watch_gateway(repo: str) -> MainWatchGateway:
    """The gateway the main watch reads main through; the caller's choice (ADR-DEV-012)."""
    return merge_gateway.board_adapter(repo)


def _loop_writing_code(issue: service.BoardIssue) -> bool:
    """Whether the delivery for ``issue`` is still writing code, read from the trace.

    The ``writing_code`` contract the loop asks during a restart (t-GH-878):
    a lane is still writing while its engine session in the shared follow
    trace is open, so the restart must wait for it. Once the trace shows the
    engine has returned (a closing lifecycle marker for that delivery), only
    its local checks or its push is left, and the new loop adopts it rather
    than holding the restart open. The probe is conservative: an unreadable
    trace, or one whose newest marker for the delivery is still open, reports
    "still writing", so a live engine is never cut (the out-of-scope
    ``running deliveries are never interrupted`` guarantee).
    """
    task = f"t-GH-{issue.external_id}"
    newest_open: str | None = None
    try:
        with service.CONFIG_DIR.joinpath("follow.jsonl").open(encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(record, dict) or record.get("task_id") != task:
                    continue
                event_type = record.get("event_type")
                if isinstance(event_type, str):
                    newest_open = event_type
    except OSError:
        return True
    # No record at all for this delivery (or it cannot be read): stay
    # conservative and keep waiting for it.
    if newest_open is None:
        return True
    return newest_open not in _RESTART_CLOSE_MARKERS


def _loop_places(
    wired: engine_lanes_wiring.WiredLanes, in_flight: InFlight, limits: Limits
) -> Callable[[], Places]:
    """The lanes the loop may fill: the hub's under its memory, the rented ones on top (issue #2575).

    A draining loop's deliveries use the hub too, so their room is added back (issue #2550).
    """
    draining = partial(restart_handoff.held, ended=loop_drain.trace_ended)
    on_hub = with_draining(wired.on_hub(in_flight.count), draining)
    return wired.places(machine_places(limits, on_hub), draining)


def work(args: argparse.Namespace) -> int:
    """Choose the next clear issue from the board and deliver it.

    By default this is the loop's selection step: read the open issues,
    pick the highest-priority eligible one (a delivery, no blockers, no
    open PR, no human decision needed), and run one delivery on it. A
    guard limits it to one delivery per run, and it refuses when no issue
    is clear. This runs one pass of the BoardLoop service (issue #104),
    so the same choice-and-deliver logic and its audit events are shared
    with the periodic loop.

    With ``--loop`` the same BoardLoop keeps running: each cycle it re-fetches
    the board and, while a lane is free and an eligible issue's expected files
    do not overlap a delivery in flight, starts it on its own lane running
    parallel to the others (DEL-R15: at most ``--max-concurrent``, default
    two). It sleeps ``--interval`` seconds between cycles until interrupted or
    ``--max-cycles`` is reached (issue #212). The loop's events land on the
    same follow trace, so a continuously running dev-org is as observable as
    a one-pass run. ``--interval 0`` is allowed for tests and scheduled runs.
    """
    if args.dry_run:
        return _dry_run(args.repo)
    # Judge the code this process loaded, before the minutes of setup below (issue #6178).
    check_checkout = checkout_staleness.reading_at_start()
    # The loop knows exactly the labels of BOARD-R9 and creates a missing one
    # with its description before the first look (never an area: label).
    board_wiring.ensure_loop_labels(args.repo)

    loop_limits = _ready_limits()
    if loop_limits is None:
        return 1
    args.interval, at_once = _rhythm(args, loop_limits)
    fetch = partial(_read_board, args.repo)
    on_event, repeats = _loop_events(args)
    lanes = _wire_lanes(args, loop_limits, at_once, on_event)
    # A hub that upgrades itself stops at a boundary and starts again on the new code (issue #1432).
    hub = upgrade.HubWatch.for_loop(args, lanes.in_flight.count, on_event)
    loop, merge_timer = _build_loop(args, fetch, lanes, hub, on_event)
    loop.check_checkout = check_checkout
    wire_steps(loop, args.repo)
    # Short memory or a high load holds the lane (issue #4114); the disk floor is a limit (issue #5092).
    loop.machine_full = machine_full_check(loop_limits)
    loop.disk_low = low_disk_check(loop_limits.free_disk_floor)
    repeat_wiring.guard_loop(loop, repeats)
    if not getattr(args, "loop", False):
        return _run_single_look(loop, fetch)
    code = _run_as_only_picker(lambda: _run_loop_merging(args, loop, merge_timer), on_event)
    if code is None:
        return 1
    hub.restart_on_new_code()
    return code


def _rhythm(args: argparse.Namespace, limits: Limits) -> tuple[float, int]:
    """The seconds between looks and the deliveries that run at once.

    Both come from the settings' ``[limits]`` table (DEL-R11), where an absent
    line keeps the table default. An explicit ``--interval`` or
    ``--max-concurrent`` overrides the settings.
    """
    interval = getattr(args, "interval", None)
    at_once = getattr(args, "max_concurrent", None)
    return (
        limits.look_every_s if interval is None else interval,
        limits.running_at_once if at_once is None else int(at_once),
    )


def _read_board(repo: str) -> list[service.BoardIssue]:
    """The open issues, or the command's end when GitHub cannot be read.

    BOARD-R39 / AC3: a command that needs the board exits 3 when GitHub
    cannot be read and no fresh stored copy holds work (issue #4301). An unreadable
    board is a refusal class of the delivery path (t-GH-615): its why and next
    step are journaled to the trace before the loop aborts, so a quiet night
    leaves the cause in the view, not only on the loop's stdout.
    """
    try:
        return stored_board_wiring.fetch_open_issues(repo)
    except DeliveryError as error:
        refusal = service.DeliveryRefusedError(
            error="the board cannot be read",
            why=str(error),
            next="dev-org status",
        )
        loop_journal.journal_loop_failed(refusal)
        raise cli_shell.unreachable(
            "the board cannot be read", why=str(error), next_step="dev-org status"
        ) from error


def _loop_events(args: argparse.Namespace) -> tuple[Sink, repeat_wiring.LoopGuard]:
    """The sink every loop event goes to, and the guard that stops a step repeating its failure."""
    # Every unexplained failure the loop journals gets one diagnosis session (issue #2026).
    on_event = diagnosis_wiring.diagnosing_sink(
        diagnosis_wiring.diagnosis_for(
            (journal := loop_events.loop_event_sink()),
            # A worktree the session adds and leaves is removed and journaled (issue #2123).
            engine_facts.ClaudeCodeDiagnosis(checkout=default_workspace(), on_event=journal),
            # A filed issue the loop would never pick is journaled with the reasons (issue #2133).
            readiness=lambda number: ready_check.issue_reasons(args.repo, number),
            # An issue already being delivered gets the cause as a comment, never a second PR (issue #4237);
            # a test an open or just-merged diagnosis PR names gets no second session (issue #5470).
            board=lambda: merge_gateway.board_adapter(args.repo),
        ),
        service.CONFIG_DIR / "follow.jsonl",
    )
    # A step that ends the same way three times is stopped and gets its issue (issue #2027).
    repeats = repeat_wiring.for_loop(on_event, lambda: _groom_board(args.repo))
    on_event = repeats.sink(on_event)
    # A test failing three unrelated deliveries in a row gets its own issue (issue #1893).
    on_event = shared_failure_wiring.for_loop(on_event, lambda: _groom_board(args.repo), default_workspace())
    return on_event, repeats


@dataclass(frozen=True)
class _Lanes:
    """Where the loop's deliveries run, and how many may run at once."""

    wired: engine_lanes_wiring.WiredLanes
    in_flight: InFlight
    deliver: Callable[[service.BoardIssue], object]
    at_once: int
    places: Callable[[], Places]


def _wire_lanes(args: argparse.Namespace, limits: Limits, at_once: int, on_event: Sink) -> _Lanes:
    """The lanes of this machine, the rented ones and the ssh nodes', with the delivery each one runs."""
    trace = service.CONFIG_DIR / "follow.jsonl"
    # The settings' lane count per engine and OpenCode's daily dollar cap set the local lanes (issue #2545).
    # A place's lanes come on top, each on a machine its delivery rents (issue #3084).
    wired = engine_lanes_wiring.from_settings(on_event, trace, delivery_wiring, at_once=at_once, args=args)

    def deliver_once(issue: service.BoardIssue) -> object:
        # A lane of a named engine runs on it (issue #2545).
        # On a rented place the arguments also name the place (issue #3084).
        return deliver_on_chosen_engine(
            wired.args_for(args, issue), issue, on_event=on_event, engine=wired.engine_of(issue)
        )

    # An issue whose attempts fail three times in a row gets its own diagnosis (issue #1152).
    deliver = flow_lessons.diagnosing_deliver(
        deliver_once, on_event, args.repo, trace, wiring.flow_lesson_parts()
    )
    # A running delivery's room is added back to the count (issue #1102).
    deliver = (in_flight := InFlight()).wrap(wired.releasing(deliver))
    # After its own lanes the loop fills each reachable ssh node's (issue #1729).
    deliver, width = node_work_wiring.with_nodes(deliver, local_lanes=wired.width(at_once), on_event=on_event)
    return _Lanes(wired, in_flight, deliver, width, _loop_places(wired, in_flight, limits))


def _guarded_fetch(repo: str, fetch: Fetch, on_event: Sink, lanes: int = 1) -> Fetch:
    """The running loop's board read, holding back what a red main or a red draft holds."""
    # A red main holds every pick but the watch's own issue (t-GH-1310).
    # A kept draft gone red stays in front of the CI hand-back (issue #1485).
    # A main red for five minutes starts one fix-forward mend (issue #4176).
    adapter = merge_gateway.board_adapter(repo)
    mend = loop_main_mend.main_mend(adapter)
    # Main red from a known test holds no lane until waiting PRs fill them or two hours pass (issue #4492).
    room = LaneRoom(lanes, lambda: waiting_for_main(adapter.list_open_prs()))
    # A red from the test of an issue closed this week reopens it as flaky (issue #5827).
    watch = MainWatchStep(main_watch_gateway(repo), on_event, mend=mend, room=room)
    # A restarted watch starts red if the journal last said red, so it writes the green (issue #6159).
    watch.red = journalled_red(service.CONFIG_DIR / "follow.jsonl")
    watch.repeat = adapter
    watch.old_titles = adapter  # a green main closes the older "Mend red main" issues (issue #6759)
    watch.fixes = adapter  # a green draft that fixes the red main is readied and armed (issue #6806)
    return watch.guard(
        # A held draft that was closed or merged frees its issue (issue #1545).
        loop_handback.red_draft_hold(fetch, lambda: _groom_board(repo), on_event)
    )


def _blockage_check(
    repo: str, on_event: Sink, lanes: int = 0, fetch: Fetch | None = None
) -> Callable[[], bool]:
    """The blockage check, with the flow watch beside it each cycle.

    The watch reports a falling merge rate on the trace (t-GH-1147), and
    lanes standing idle against the ``lanes`` configured (issue #3629).
    Given the board's ``fetch``, it also holds a split that keeps failing (issue #3638),
    and lifts that hold once the issue is rewritten (issue #3688).
    """
    trace = service.CONFIG_DIR / "follow.jsonl"
    check = loop_merge_pass.loop_blockage_check(repo)
    if fetch is not None:
        # A top blocker whose split keeps failing is first held for a set time (issue #3955).
        check = flow_rate.watched(check, timed_split_hold_watch(trace, fetch, on_event))
        check = flow_rate.watched(check, split_hold_watch(trace, fetch, lambda: _groom_board(repo), on_event))
        check = flow_rate.watched(check, split_lift_watch(trace, fetch, lambda: _groom_board(repo), on_event))
        # An idle spell's blocker that is a clean slice is labelled ready (issue #3889).
        check = flow_rate.watched(
            check, ready_blocker_watch(trace, fetch, lambda: _groom_board(repo), on_event)
        )
        # The stopped issues are counted, with a lesson when they keep growing (issue #4109).
        check = flow_rate.watched(check, stopped_count_watch(fetch, lambda: _groom_board(repo), on_event))
        # The work set aside is counted once a day, with a lesson when it keeps growing (issue #4498).
        check = flow_rate.watched(
            check, daily_set_aside_watch(trace, fetch, lambda: _groom_board(repo), on_event)
        )
    # A quality history behind main's merges is named with its fix (issue #3748).
    check = flow_rate.watched(check, stale_quality_watch(trace, on_event))
    # An issue whose last three attempts failed one test goes to the groomer (issues #3794, #4810).
    check = same_test_watches(check, trace, fetch, lambda: _groom_board(repo), on_event)
    # A rule that met its situations and never acted files one lesson a day (issue #4446).
    check = flow_rate.watched(check, silent_rule_watch(trace, lambda: _groom_board(repo), on_event))
    check = flow_rate.watched(check, daily_losses_watch(trace, on_event, issues=fetch))  # issue #4500
    check = flow_rate.watched(
        check, fix_effect_watch(trace, lambda: _groom_board(repo), on_event)
    )  # issue #4502
    if fetch is not None:
        # Once a day a session that only reads finds why the largest of those stops happen (issue #4501).
        reader = engine_facts.ClaudeCodeReader(default_workspace())
        check = flow_rate.watched(
            check, self_questions_watch(trace, fetch, lambda: _groom_board(repo), on_event, reader)
        )
    return flow_rate.watched(
        check,
        flow_rate.FlowWatch(
            read=lambda: flow_rate.read_flow_records(trace),
            # A fall files its own lesson issues (issue #1149).
            emit=flow_lessons.responding_sink(on_event, repo, trace, wiring.flow_lesson_parts()),
            lanes=lanes,
        ),
    )


def board_keeper(
    store: PostgresStore | None, on_event: Sink, delivered: board_wiring.Delivered | None = None
) -> Callable[[list[service.BoardIssue]], None] | None:
    """What each look does with the board: keep its graph, then report each stored task that differs."""
    if store is None:
        return None
    record = CopyRecorder(store, on_event, backlog.TRACKER, backlog.UNREADABLE_STORE)
    return comparing(GraphKeeper(store, on_event, delivered), record)


def board_step(
    store: PostgresStore | None,
    on_event: Sink,
    open_numbers: Callable[[], frozenset[int]] = frozenset,
    delivered: board_wiring.Delivered | None = None,
) -> Callable[[list[service.BoardIssue]], None]:
    """The loop's whole board step: fill the stored tasks, then keep the graph and count what differs.

    ``open_numbers`` gives the open issues of a complete live read, so a task
    whose issue has closed is closed too (issue #4615).

    A store lost while the loop runs is written to the trace and never stops
    the look, so the loop still picks from the board (issue #4439).
    """
    fill = loop_task_mirror.loop_backlog_fill(store, on_event, open_numbers)
    keep = board_keeper(store, on_event, delivered)

    def step(issues: list[service.BoardIssue]) -> None:
        fill(issues)
        if keep is None:
            return
        try:
            keep(issues)
        except hub_store.UNREACHABLE as error:
            on_event("graph.keep_failed", {"error": str(error)})

    return step


def _build_loop(
    args: argparse.Namespace, fetch: Fetch, lanes: _Lanes, hub: upgrade.HubWatch, on_event: Sink
) -> tuple[BoardLoop, MergeTimer | None]:
    """The loop with every step it is built with, and the timer that merges beside a running one."""
    # The store keeps the dependency graph; each look's board only proposes (issue #1249).
    graph_store = durable_store.open_store()
    # A look merges in its cycle, a loop on its timer (issue #1572); a stored stop holds both (#3543).
    hold = loop_control.StoppedHold(on_event)
    merge_step, timer = merge_step_wiring.step_and_timer(args, on_event, _groom_board, _pr_gateway, hold)
    fetch = hold.picking(fetch)
    # The look's own read, noted before a red main holds issues back from it (issue #4615).
    open_numbers = board_wiring.OpenNumbers()
    look = open_numbers.noting(fetch)
    loop = BoardLoop(
        keep_board=board_step(graph_store, on_event, open_numbers, board_wiring.delivered_reader(args.repo)),
        places=lanes.places,
        fetch=_guarded_fetch(args.repo, look, on_event, lanes.at_once)
        if getattr(args, "loop", False)
        else look,
        deliver=lanes.deliver,
        # Held back: CI wait (issue #1322), diagnosis wait (issue #2029, #6848), unknown engine label (#4473).
        select_fn=engine_label.selecting(
            engine_label.hold_rule(args),
            loop_retry_gate(args.repo).selecting(
                loop_kept_partial.SameFailureHold(lambda: _groom_board(args.repo)).selecting(
                    ready_on_ci_round.skipping_waiting(pick)
                )
            ),
        ),
        on_event=loop_stall_facts.unexplained_idle_sink(
            on_event, lambda: flow_lessons._adapter(args.repo, wiring.flow_lesson_parts())
        ),
        stop_requested=loop_handover.guarded_stop(hub.wrap(loop_control._loop_stop_marker())),
        reconcile=loop_merge_pass.reconcile_hook(args.repo, durable_store.open_store(read_only=True)),
        max_concurrent=lanes.at_once,
        engine_lanes=lanes.wired.lanes,
        measure_delivery=delivery_work_wiring.delivery_work_measure(args.repo),
        tmux_tick=loop_tmux._tmux_tick,
        merge_pass=merge_step,
        blockage_check=_blockage_check(args.repo, on_event, lanes.at_once, fetch),
        propose_splits=evidence_split.both_split_steps(
            loop_merge_pass.loop_propose_splits(args.repo, board_wiring.fetch_open_issues),
            evidence_split.loop_flag_unfinished(args.repo),
        ),
        escalate=loop_escalation.loop_escalate(args.repo, loop_merge_pass.loop_merge_snapshots),
        writing_code=_loop_writing_code,
        # An ended delivery holds no lane (issue #2523); a running diagnosis holds its issue (issue #5438).
        held_issues=diagnosis_wiring.held_with(lambda: restart_handoff.held(ended=loop_drain.trace_ended)),
        held_lanes=lambda: restart_handoff.held_lanes(ended=loop_drain.trace_ended),
        on_draining=loop_drain.DrainHandOff(on_event, loop_control._consume_stop_marker),
        forgive_attempt=attempt_forgiver(Path.cwd()),  # broken checks spend no attempt (issue #4791)
    )
    return loop, timer


def _run_as_only_picker(run: Callable[[], int], on_event: Sink) -> int | None:
    """Run the periodic loop and give its exit code, or None when another loop still picks work."""
    # At most one loop picks new work (t-GH-1200): refuse beside a live picker.
    blocking = loop_handover.claim()
    if blocking is not None:
        sys.stdout.write(f"dev-org work: loop {blocking} still picks work; no second loop starts\n")
        return None
    try:
        # The watch reads the exit code before it starts the next loop (issue #1826).
        with loop_control.holding_loop_lock():
            return loop_stop_reason.exit_noted(run)
    finally:
        on_event(loop_handover.DRAINED_EVENT, loop_handover.drained())


def _run_single_look(loop: BoardLoop, fetch: Fetch) -> int:
    """Look once and deliver at most one issue; with none clear, say why for each open one."""
    if loop.run_once() is not None:
        return 0
    reasons = [f"#{i.external_id}: {service.eligible(i)}" for i in fetch()]
    print("dev-org work: no clear eligible issue to deliver right now.")  # noqa: T201
    for reason in reasons:
        print(f"  {reason}")  # noqa: T201
    return 1


def loop_retry_gate(repo: str) -> retry_wiring.TraceGate:
    """The retry gate on the follow trace, asking GitHub whether a fix merged (issue #2029)."""
    return retry_wiring.TraceGate(
        service.CONFIG_DIR / "follow.jsonl", lambda ref: _groom_board(repo).pr_merged(pr=ref)
    )


def _dry_run(repo: str) -> int:
    """The loop's dry run, then the steps the repeat guard and the retry gate would refuse."""
    code = dry_run.work(repo)
    trace = service.CONFIG_DIR / "follow.jsonl"
    lines = list(repeat_wiring.dry_run_lines(trace))
    try:
        issues = board_wiring.fetch_open_issues(repo)
    except DeliveryError:
        issues = []  # the dry run above already said the board cannot be read
    lines += retry_wiring.dry_run_lines(issues, trace, lambda ref: _groom_board(repo).pr_merged(pr=ref))
    for line in lines:
        sys.stdout.write(line + "\n")
    return code


def wire_steps(loop: BoardLoop, repo: str) -> None:
    """Set the loop's optional steps; each one the core only knows by contract (ADR-DEV-012)."""
    # An idle lane prepares the backlog (issue #1224): the caller supplies the proposer (issue #1243).
    loop.idle_groom = idle_groom_step(repo, _groom_board, wiring.groom_parts())
    # Too few ready issues for the lanes drafts one for the costliest import (issue #4205).
    coupling = coupling_wiring.coupling_step(lambda: _groom_board(repo), lambda: loop.max_concurrent)
    loop.idle_groom.coupling = coupling  # type: ignore[attr-defined]
    loop.cycle_begins = board_wiring.new_board_cycle  # one live board read a cycle (issue #6873)
    loop.disk_low = low_disk_check()  # a full disk starts no delivery, writes disk.low (issue #1882)
    loop.hub_pause = HubPause(loop_control.missing_on_the_hub, recheck=loop_control.missing_named)
    checks_pause = ChecksPauseFile(Path.cwd())  # broken checks wait for dev-org start (issue #5601)
    loop.store_checks_pause = checks_pause.store
    loop.checks_pause_lifted = checks_pause.lifted
    refusal_pause = RefusalPauseFile()  # a provider refusal waits for dev-org start (issue #5693)
    loop.provider_pause.store, loop.provider_pause.lifted = refusal_pause.store, refusal_pause.lifted
    loop.stuck_prs = stuck_pr_wiring.stuck_reader(repo)  # at the open PR limit, mend one (issue #4808)
    loop.look_dump_path = forms.state_dir() / "loop-look-overdue.txt"  # an overdue look's stacks (#3274)
    quiet_wiring.watch_silences(loop, forms.config_dir() / "follow.jsonl")  # issues #5159, #5477
    loop.diagnosing = diagnosis_wiring.RUNNING.held  # a diagnosis keeps its files taken (issue #5437)

    # A PR sent back with a review or a red CI run goes back to the engine (issues #1236, #1326, #1350).
    def board() -> merge_gateway.GitHubBoard:
        return _groom_board(repo)

    # A look that picks nothing refills the ready stock from the open epics (issue #1531).
    # It drafts beside the loop (issue #2542), and reads the whole board so none repeats (issue #3001).
    reads = (refill_wiring.module_map_text, refill_wiring.kept_hotspots, refill_wiring.specification_text)
    step = loop_refill.idle_refill_step(loop, board, lambda: board_wiring.fetch_open_issues(repo), reads)
    loop.select_fn = refill_wiring.refilling(loop.select_fn, refill_wiring.in_background(step))

    # The red-CI hand-back and the sent-back step, wired in the loop wiring (issue #3651).
    loop.review_retry = loop_handback.review_retry(
        board,
        loop.on_event,
        # A PR red only from main is brought up to date once main is fixed (issue #3346).
        lambda red: merge_step_wiring.branch_update_on(board)("", red.pr),
        service.CONFIG_DIR / "follow.jsonl",
        owner=repo.split("/", maxsplit=1)[0],  # only the operator's change request goes back (GIT-R28)
    )
    # An issue whose drafts keep failing the same test names it, then is held (issue #1560).
    loop.fetch = loop_handback.remembering_failures(loop.fetch, board, loop.on_event)
    loop.rework_relief = rework_relief()  # a split pending never holds a rework (issue #3620)
    loop.open_pr_limit = _open_pr_limit()  # at the limit a lane only mends a PR (issue #4671)
    # An issue whose branch adds nothing to main stops being picked (issue #1801).
    # Its label write, when it fails, holds the issue until a look lands it (issue #5738).
    stop = already_on_main(merge_gateway.board_adapter(repo))
    loop.already_on_main = holding_label_writes(stop, loop.label_writes)


def _run_loop_merging(args: argparse.Namespace, loop: BoardLoop, timer: MergeTimer | None) -> int:
    """Run the loop with its merge timer beside it, stopped when the loop ends (issue #1572)."""
    if timer is None:
        return _run_loop(args, loop)
    timer.start()
    try:
        return _run_loop(args, loop)
    finally:
        timer.stop()


def _run_loop(args: argparse.Namespace, loop: BoardLoop) -> int:
    """Run the periodic loop to its stop or its budget, and report the end.

    A periodic run: the BoardLoop itself paces the re-fetch, so dev-org runs
    continuously instead of one pass per process invocation. A graceful stop
    is the loop's boundary-stop (issue #225): SIGINT and the loop-wide
    ``dev-org interrupt`` ask it to stop between cycles, letting an active
    delivery finish instead of cutting it mid-run. The refuse-at-start guard
    (t-GH-441) turns a checkout behind ``origin/main`` into one clear line
    and a non-zero exit, so a stale checkout never starts a session.
    """
    # Every end of the run writes ``loop.stopped`` with its reason (issue #1826).
    # A loop that ended without a stop gets its stop first, cause lost (issue #5888).
    # The start names the copy it runs from, installed or a checkout (DEL-R35, issue #6114).
    reasons = loop_stop_reason.StopReasons(
        loop, loop.on_event, requester=loop_control.stop_requester, lost=loop_journal.lost_loop_stop
    )
    reasons.install = install_copy.install_facts
    reasons.install_signals()
    # The loop names the delivery version it starts with (t-GH-852, AC1): the
    # pinned known-good commit, or the running checkout's HEAD when unpinned,
    # so a human at the console can tell which dev-org code this loop runs.
    held = len(loop.held_issues()) if loop.held_issues is not None else 0  # issue #2550
    lanes = lanes_line(None if loop.places is None else loop.places(), loop.max_concurrent, held=held)
    print(f"dev-org work: loop starting on {checkout_staleness._pin_startup_line()}; {lanes}")  # noqa: T201
    try:
        delivered = reasons.run(lambda: loop.run(max_cycles=args.max_cycles, interval_s=args.interval))
    except CheckoutStaleError as error:
        # A checkout behind origin/main never starts a session (t-GH-441).
        loop_control._consume_stop_marker()
        print(f"dev-org work: {error}")  # noqa: T201
        return 1
    # Read the request before consuming it: the marker half of
    # ``requested_stop`` is the file itself, so reading after the consume
    # always saw no request and a marker stop ended the loop without a word.
    requested_stop = loop.requested_stop
    # A graceful stop request is one-shot: consume it so a later, intentional
    # start (a new version taking over) is not stopped by a stale request. A
    # loop that drained took its request when draining began; the request there
    # now is a newer one for the loop beside it, so it stays (t-GH-1297).
    if not getattr(loop.on_draining, "handed_off", False):
        loop_control._consume_stop_marker()
    if requested_stop:
        print(  # noqa: T201
            "dev-org work: graceful stop requested; the active delivery finished "
            "and the loop stopped at the next boundary."
        )
    if delivered == 0:
        print("dev-org work: no clear eligible issue delivered in this loop run.")  # noqa: T201
        return 1
    return 0
