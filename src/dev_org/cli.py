"""Command line for dev-org."""

from __future__ import annotations

import argparse
import contextlib
import contextvars
import dataclasses
import hashlib
import importlib
import itertools
import json
import os
import pathlib
import shlex
import shutil
import signal
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

import psycopg

from dev_org.agents.acp_adapter import OpenCodeApcAdapter
from dev_org.agents.remote_engine import RemoteEngine, SSHRemoteTransport
from dev_org.agents.session_history import (
    SessionHistory,
    opencode_session_store,
    transcript_supported,
)
from dev_org.agents.session_steer import SessionSteer, SteerError
from dev_org.completion import COMMAND_HELP, COMMAND_OPTIONS, Option
from dev_org.completion import script as completion_script
from dev_org.core.board import BoardIssue, eligible, select
from dev_org.core.board_loop import BoardLoop
from dev_org.core.comm import SessionComms, UnknownRoleError
from dev_org.core.delivery import (
    DeliveryError,
    DeliveryRunner,
    EngineAdapter,
    default_worktrees_root,
    delivery_branch,
    make_policy,
)
from dev_org.core.merge import (
    MergeDecision,
    MergeService,
    MergeStateStore,
    higher_risk,
    make_merge_policy,
    review_summary,
    risk_from_declaration,
    risk_from_labels,
)
from dev_org.core.message_channel import MessageChannel
from dev_org.core.session_registry import SessionRegistry
from dev_org.core.tmux_sessions import TmuxSessions
from dev_org.core.work_view import WorkView
from dev_org.core.work_view import _describe as _describe_payload
from dev_org.gateway.github import GitHubAdapter
from dev_org.gateway.service import GatewayService, OperationJournal
from dev_org.identity import IdentityDeniedError, PrincipalContext, verify_identity
from dev_org.knowledge.memory import KnowledgeProposal, ScopeRefusedError
from dev_org.mcp.registry import AccessLevel, role_access_level
from dev_org.profile import (
    DEFAULT_HUB_DSN,
    ProfileError,
    allowed,
    hub_credentialed,
    mandate_reason,
    resolve_profile,
)
from dev_org.state import PostgresOperationJournal
from dev_org.state.models import Attempt, Event, Task
from dev_org.state.pg_store import PostgresStore
from dev_org.state.store import InMemoryStore

if TYPE_CHECKING:
    from collections.abc import Callable

#: Every verb this command has. The documentation test requires each one to
#: appear in a worked example, so a verb cannot be added without one.
COMMANDS: tuple[str, ...] = (
    "check",
    "compare",
    "completion",
    "cooperate",
    "deliver",
    "follow",
    "init",
    "inbox",
    "interrupt",
    "knowledge",
    "message",
    "model",
    "merge",
    "node",
    "reconstruct",
    "roles",
    "session",
    "sessions",
    "send",
    "steer",
    "thread",
    "tmux",
    "work",
    "workload",
)

#: The dispatch nodes a delivery can run on (ADR-DEV-018; the documented
#: pair-matrix docs/cross-engine-cross-node-matrix.md). ``local`` runs the
#: engine session on this machine; ``targon`` and ``hippius`` run it over ssh
#: on a rented TEE worker node (bittensor compute). The list is the caller's
#: composition surface (ADR-DEV-012), never core knowledge of a transport.
DISPATCH_NODES: tuple[str, ...] = ("local", "targon", "hippius")

#: dev-org's own config, where the GitHub App id and the repo live.
CONFIG_DIR = pathlib.Path.home() / ".config" / "dev-org"
KEYS_FILE = CONFIG_DIR / "keys.env"
PEM_FILE = CONFIG_DIR / "dev-org-app.pem"

#: The loop-wide graceful-stop marker: `dev-org interrupt` writes it, and a
#: running `dev-org work --loop` polls it at each cycle boundary so a separate
#: process can ask the loop to stop between cycles (issue #225).
STOP_MARKER = CONFIG_DIR / "loop-stop"


def _read_key(name: str) -> str | None:
    """One ``NAME=value`` line from dev-org's own keys file."""
    try:
        for line in KEYS_FILE.read_text().splitlines():
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1].strip()
    except OSError:
        return None
    return None


def init(args: argparse.Namespace) -> int:
    """Map the repo, CI, board, and resources; establish project links."""
    del args  # the startup contract is issue #4; arguments will be added with it
    print("dev-org init: not implemented yet; issue #4 defines the startup contract")  # noqa: T201
    return 0


def _install_hooks() -> None:
    """Point the checkout's ``core.hooksPath`` at the repository's own hooks.

    This is how ``dev-org check`` installs the ``pre-commit`` hook that
    refuses a commit in the main checkout (t-GH-260), so the discipline is
    armed wherever a delivery runs the check instead of depending on a
    developer setting it by hand. It only acts when no hooks path is chosen
    yet: a value a user already set is respected, never clobbered, and an
    unset value is set to the repository's ``.githooks``, which is idempotent.
    A checkout that is not a git repository is left untouched.
    """
    git = shutil.which("git")  # S607: an absolute path, not a partial one
    if git is None:
        return  # git is not on this machine; nothing to configure
    try:
        got = subprocess.run(  # noqa: S603 - our own literal arguments
            [git, "config", "--get", "core.hooksPath"], capture_output=True, text=True, check=False
        )
    except OSError:
        return  # git is not available on this machine; nothing to configure
    if got.returncode == 0:
        return  # a hooks path is already chosen; respect the caller's choice
    subprocess.run([git, "config", "core.hooksPath", ".githooks"], check=False)  # noqa: S603 - our own literal arguments


def check(args: argparse.Namespace) -> int:
    """Run the repository's fast checks: the same lines CI runs.

    The progress trace that a running delivery writes must not make the
    check fail (issue #147): the documented-commands tests read it, so a
    live delivery's own trace would turn a sound check red. The trace is
    moved aside for the run and restored afterwards, so the check is
    deterministic whether or not a delivery is in flight.
    """
    del args
    _install_hooks()
    gates = ["uv run ruff check . && uv run ruff format --check .", "uv run mypy src"]
    # When this command runs inside pytest (a documented-command test calls
    # it), running pytest again would recurse into the very test that called
    # us. So the pytest gate is added only outside a test run.
    if "PYTEST_CURRENT_TEST" not in os.environ:
        gates.append("uv run pytest -q")
    trace = CONFIG_DIR / "follow.jsonl"
    backup: pathlib.Path | None = None
    had_trace = trace.exists()
    if had_trace:
        # Copy the live trace aside (not rename) so a delivery that appends
        # to the original path during the check keeps its rows; the restore
        # below merges the backup with any rows appended meanwhile (issue
        # #167). Renaming would leave the live path open to the delivery,
        # which recreates it, and restoring the backup over it would drop
        # the rows appended during the check.
        backup_path = CONFIG_DIR / "follow.jsonl.check-bak"
        try:
            trace.copy(backup_path)
        except OSError:
            backup = None  # a copy failure leaves the live trace untouched
        else:
            backup = backup_path
    try:
        for gate in gates:
            result = subprocess.run(gate, shell=True, capture_output=True, text=True, check=False)  # noqa: S602
            if result.returncode:
                print("checks failed; run the gates to see the errors")  # noqa: T201
                return 1
        print("All checks passed!")  # noqa: T201
        return 0
    finally:
        if had_trace and backup is not None and backup.exists():
            _merge_trace_back(backup, trace)


def _merge_trace_back(backup: pathlib.Path, trace: pathlib.Path) -> None:
    """Merge a check's trace backup with rows appended during the check.

    The live trace may have gained rows while the check ran (a delivery
    appends to it). Restoring by renaming the backup over it would drop
    them (issue #167). Instead, the backup's rows are kept, then any rows
    in the current trace that are not already in the backup are appended
    after them — so an untouched trace is restored exactly, and rows
    appended during the check survive. The backup file is removed when the
    merge succeeds.
    """
    try:
        before = backup.read_text(encoding="utf-8").splitlines()
        current = trace.read_text(encoding="utf-8").splitlines() if trace.exists() else []
    except OSError:
        return  # a merge failure leaves the backup and trace as they are
    if current == before:
        merged = before
    else:
        # Rows already in the backup stay once; appended rows follow.
        seen = set(before)
        appended = [line for line in current if line not in seen]
        merged = before + appended
    try:
        trace.write_text("".join(line + "\n" for line in merged), encoding="utf-8")
        backup.unlink()
    except OSError:
        return


def deliver(args: argparse.Namespace) -> int:
    """Run one live delivery: a real issue to a real PR.

    Needs the GitHub App id (``GITHUB_APP_ID`` in
    ``~/.config/dev-org/keys.env``) and the app's private key
    (``~/.config/dev-org/dev-org-app.pem``). The engine is OpenCode over
    ACP, run in a fresh working copy of this repository.
    """
    issue = args.issue
    if args.dry_run:
        print(f"dev-org deliver: would deliver GH-{issue} on {args.repo} (dry run, no PR)")  # noqa: T201
        return 0
    return _run_delivery(args, external_id=f"GH-{issue}")


def _work_dry_run(repo: str) -> int:
    """Show what the next delivery would be, without delivering anything.

    Reads the board and runs the real selection, then prints the chosen
    issue — this is how an operator checks the intended order before
    starting the loop (HANDOVER §1; issue #254). When the board cannot be
    read (no GitHub token in CI, for example), it says so plainly instead
    of pretending, so the documented output stays deterministic.
    """
    try:
        issues = _fetch_open_issues(repo)
    except DeliveryError as error:
        del error  # the reason is variable; the documented line stays fixed
        print(  # noqa: T201
            "dev-org work: would read the board and deliver the next eligible issue; board unreachable here."
        )
        print("dev-org work: dry run, no PR opened.")  # noqa: T201
        return 1
    chosen = select(issues)
    if chosen is None:
        print("dev-org work: dry run — no clear eligible issue to deliver right now.")  # noqa: T201
        return 0
    print(f"dev-org work: would deliver #{chosen.external_id} [{chosen.title}]")  # noqa: T201
    print("dev-org work: dry run, no PR opened.")  # noqa: T201
    return 0


def work(args: argparse.Namespace) -> int:
    """Choose the next clear issue from the board and deliver it.

    By default this is the loop's selection step: read the open issues,
    pick the highest-priority eligible one (a delivery, no blockers, no
    open PR, no human decision needed), and run one delivery on it. A
    guard limits it to one delivery per run, and it refuses when no issue
    is clear. This runs one pass of the BoardLoop service (issue #104),
    so the same choice-and-deliver logic and its audit events are shared
    with the periodic loop.

    With ``--loop`` the same BoardLoop keeps running: it re-fetches the
    board, chooses, and delivers one issue per cycle, sleeping
    ``--interval`` seconds between cycles, until interrupted or
    ``--max-cycles`` is reached (issue #212). The loop's events land on
    the same follow trace, so a continuously running dev-org is as
    observable as a one-pass run. ``--interval 0`` is allowed for tests
    and scheduled runs.
    """
    if args.dry_run:
        return _work_dry_run(args.repo)

    def deliver(issue: BoardIssue) -> object:
        return _run_delivery(args, external_id=f"GH-{issue.external_id}")

    loop = BoardLoop(
        fetch=lambda: _fetch_open_issues(args.repo),
        deliver=deliver,
        on_event=_loop_event_sink(),
        stop_requested=_loop_stop_marker(),
    )
    if getattr(args, "loop", False):
        # A periodic run: the BoardLoop itself paces the re-fetch, so dev-org
        # runs continuously instead of one pass per process invocation. A
        # graceful stop is the loop's boundary-stop (issue #225): SIGINT and
        # the loop-wide `dev-org interrupt` ask it to stop between cycles,
        # letting an active delivery finish instead of cutting it mid-run.
        _install_loop_stop_signals(loop)
        delivered = loop.run(max_cycles=args.max_cycles, interval_s=args.interval)
        # A graceful stop request is one-shot: consume it so a later, intentional
        # start (a new version taking over) is not stopped by a stale request.
        _consume_stop_marker()
        if loop.requested_stop:
            print(  # noqa: T201
                "dev-org work: graceful stop requested; the active delivery finished "
                "and the loop stopped at the next boundary."
            )
        if delivered == 0:
            print("dev-org work: no clear eligible issue delivered in this loop run.")  # noqa: T201
            return 1
        return 0
    chosen = loop.run_once()
    if chosen is None:
        issues = _fetch_open_issues(args.repo)
        reasons = [f"#{i.external_id}: {eligible(i)}" for i in issues]
        print("dev-org work: no clear eligible issue to deliver right now.")  # noqa: T201
        for reason in reasons:
            print(f"  {reason}")  # noqa: T201
        return 1
    return 0


def _node_mode(node: str) -> str:
    """How a delivery runs on a dispatch node: locally or over the remote ssh transport.

    ``local`` is this machine; ``targon`` and ``hippius`` are remote worker
    nodes reached through the remote-engine adapter's ssh transport (issue
    #201). This is the caller's composition choice, never core knowledge.
    """
    return "local" if node == "local" else "remote"


def _validate_dispatch(node: str, model: str | None) -> None:
    """Refuse an unknown dispatch node or model value with a concrete diagnostic.

    ``--node`` must name one of the known dispatch nodes and ``--model``, when
    given, must be non-empty and carry no whitespace; anything else is a
    concrete refusal before any lease is acquired or engine session starts, so
    a typo never silently falls back to a default (issue #208).
    """
    if node not in DISPATCH_NODES:
        message = f"unknown node {node!r}; expected one of {', '.join(DISPATCH_NODES)}"
        raise DeliveryError(message)
    if model is not None and (not model.strip() or any(part.isspace() for part in model)):
        message = f"the model {model!r} is not a single token"
        raise DeliveryError(message)


def node(args: argparse.Namespace) -> int:
    """List the dispatch nodes a delivery can run on, and how (t-GH-208).

    An observation primitive: ``dev-org node`` shows the three known execution
    sites — ``local``, ``targon``, ``hippius`` — and how a delivery on each
    runs (in place, or over the remote ssh transport). ``--node <name>``
    drills into one node and says what a delivery on it requires. Nothing here
    touches the board, the store, or the work; an unknown ``--node`` value is
    refused with a concrete diagnostic.
    """
    target = getattr(args, "node", None)
    if target:
        try:
            _validate_dispatch(target, None)
        except DeliveryError as error:
            print(f"dev-org node: {error}")  # noqa: T201
            return 1
        mode = _node_mode(target)
        if mode == "local":
            run = "runs the engine session on this machine"
            req = "the ACP engine session to run locally"
        else:
            run = f"runs the engine session over ssh on a rented TEE node ({target})"
            req = "an ssh transport to the node (a bittensor compute lease)"
        print(f"dev-org node: {target}")  # noqa: T201
        print(f"  {run}")  # noqa: T201
        print(f"  requires: {req}")  # noqa: T201
        print("  model: the engine model from --model, else the OpenCode config")  # noqa: T201
        return 0
    print(f"dev-org node: {len(DISPATCH_NODES)} dispatch node(s) available")  # noqa: T201
    for name in DISPATCH_NODES:
        print(f"  {name:<8} {('local run' if name == 'local' else 'remote run over ssh')}")  # noqa: T201
    return 0


def model(args: argparse.Namespace) -> int:
    """Show how a delivery's engine model is chosen (t-GH-208).

    An observation/set primitive: states the engine-model resolution a delivery
    uses — the explicit ``--model`` on the delivery verb if given, else the
    OpenCode config's model, else the engine default — and that the choice is
    recorded in the delivery's session. ``--model`` on ``deliver``/``work``
    sets the model for one delivery session; this command shows the rule and
    the nodes it applies to. Nothing here touches the board, the store, or the
    work.
    """
    target = getattr(args, "node", None)
    if target:
        try:
            _validate_dispatch(target, None)
        except DeliveryError as error:
            print(f"dev-org model: {error}")  # noqa: T201
            return 1
    print("dev-org model: how a delivery's engine model is chosen")  # noqa: T201
    print("  --model <model>   set it for one delivery (recorded in the session)")  # noqa: T201
    print("  (none)            the OpenCode config model, else the engine default")  # noqa: T201
    print(f"  applies to nodes: {', '.join(DISPATCH_NODES)}")  # noqa: T201
    return 0


def _loop_event_sink() -> Callable[[str, dict[str, object]], None]:
    """An audit sink for BoardLoop events: append each to the follow trace.

    Loop choices and results are events (A28); appending them to the same
    trace that ``dev-org follow`` reads keeps the loop's work observable
    with the deliveries. The sink is best-effort: a trace write failure
    never fails the loop.
    """
    trace = CONFIG_DIR / "follow.jsonl"

    def sink(event_type: str, payload: dict[str, object]) -> None:
        try:
            # The same task id the delivery runner builds (t-GH-<number>), so
            # the loop's events merge with the engine's into one work-view
            # row instead of a duplicate (#94 vs t-GH-94).
            number = str(payload.get("external_id") or "")
            task_id = f"t-GH-{number}" if number else ""
            with trace.open("a", encoding="utf-8") as handle:
                handle.write(
                    json.dumps(
                        {
                            "event_type": event_type,
                            "task_id": task_id,
                            "title": str(payload.get("title") or ""),
                            "source": "dev-org-loop",
                            "occurred_at": datetime.now(UTC).isoformat(),
                            "payload": payload,
                        }
                    )
                    + "\n"
                )
        except OSError:
            return

    return sink


def interrupt(args: argparse.Namespace) -> int:
    """Ask a running ``dev-org work --loop`` to stop gracefully (loop-wide).

    Writes a durable marker the running loop checks at its next cycle boundary.
    The loop stops BETWEEN cycles: a delivery that is already running is
    allowed to finish (its engine per section 4.1) before the loop exits, so a
    delivery is never cut mid-run by the request (issue #225). This is the
    loop-wide interrupt surface; per-task checkpointing is the engine adapter's
    own ``Interrupt and end`` / ``Continue or hand over`` contract (section
    4.1), reached through the engine, not through this command.
    """
    del args
    try:
        STOP_MARKER.parent.mkdir(parents=True, exist_ok=True)
        # Writing is idempotent: a second request while one is pending still
        # reports the request, not a confirmed termination (the loop records
        # the actual stop in its audit trail when it reaches the boundary).
        STOP_MARKER.write_text("", encoding="utf-8")
    except OSError:
        print("dev-org interrupt: could not write the stop request; nothing sent.")  # noqa: T201
        return 1
    print("dev-org interrupt: requested the running loop to stop at its next cycle boundary.")  # noqa: T201
    return 0


def _loop_stop_marker() -> Callable[[], bool]:
    """Whether a loop-wide ``dev-org interrupt`` request is pending.

    The marker ``CONFIG_DIR/loop-stop`` is a durable request: a running loop
    polls it at each cycle boundary from a separate process. It is consumed by
    the loop when it handles the request, so one request stops the loop once
    and a later, intentional start (blue/green take-over) is not stopped by a
    stale marker.
    """
    return STOP_MARKER.exists


def _consume_stop_marker() -> None:
    """Acknowledge a loop-wide stop request by removing its marker.

    Best-effort: a failure to remove the marker never fails the loop; the
    request is considered handled when the loop has stopped at its boundary.
    """
    with contextlib.suppress(OSError):
        STOP_MARKER.unlink()


def _install_loop_stop_signals(loop: BoardLoop) -> None:
    """Route SIGINT/SIGTERM to a graceful loop stop instead of an abrupt abort.

    The default SIGINT handler raises KeyboardInterrupt through the loop, which
    would cut an active delivery mid-run. This handler only records the request;
    ``BoardLoop.run`` then stops at the next cycle boundary, so a delivery that
    is running is allowed to finish first (issue #225). It only
    installs the handlers when signals can be configured for this process (not,
    for example, when running as a thread), so a test or embedded caller is not
    broken.
    """

    def stop(_signum: int, _frame: object) -> None:
        loop.request_stop()

    try:
        signal.signal(signal.SIGINT, stop)
        signal.signal(signal.SIGTERM, stop)
    except ValueError:
        # signal() raises ValueError when the call must run in the main thread
        # (a threaded caller); the loop still honors a marker-based stop.
        return


def follow(args: argparse.Namespace) -> int:
    """Show the organisation's event stream, timestamped, from the durable log.

    Reads the authoritative event log (PostgreSQL, issue #90) and prints the
    events in order — event type, time, task, source — so an operator sees a
    timestamped trace of everything the organisation does. It is a read-only
    view (section 3, 8.2): nothing here changes the board, the store, or the
    work.

    The stream is bounded and cursor-based (issue #169): each refresh fetches
    at most ``_FOLLOW_LIMIT`` events after the last sequence number it streamed,
    so re-running it never re-reads the whole history and keeps the operator's
    earlier output (and scroll position) on screen. The first refresh, or one
    after the log was reset, shows the recent tail as the seed. When the
    durable log is unreachable it falls back to the temporary JSONL trace and
    says so honestly; it never claims a full history it does not have.

    Each row now carries the payload insight (files changed, commit subject)
    and the same engine/model/attempt identity the tmux pane shows, and
    repeated identical poll rows collapse into one row with a count, so the
    operator follows the distinct steps of each delivery rather than the
    engine's working-tree poll noise (issue #199).

    With a ``--task`` or a time range (``--since``/``--until``) it looks back:
    it reads that delivery's (or that window's) events and shows only their
    distinct steps, in order — a truthful backward look into the log.
    """
    task = args.task_id
    since = getattr(args, "since", None)
    until = getattr(args, "until", None)
    look_back = task is not None or since is not None or until is not None
    if look_back:
        return _follow_lookback(task=task, since=since, until=until)
    reader = getattr(args, "cursor", None) or _follow_default_reader()
    watch = getattr(args, "watch", None)
    cursor_path = _follow_cursor_path(reader)
    if watch:
        # A live mode: refresh on the interval, each refresh continuing from
        # this reader's own cursor. --watch 0 is a one-shot (the historical
        # behaviour); the default 5 s matches the tmux pane cadence (#302).
        # While there is nothing new, a spinner shows the stream is alive
        # instead of repeating "no new events" on every refresh.
        watch_state = _FollowWatchState()
        interval = float(watch) if watch not in (None, 0) else 0.0
        if interval <= 0:
            _follow_once(cursor_path, watch=True, state=watch_state)
            return 0
        spin = itertools.cycle("|/-\\")
        while True:
            # Clear the previous spinner before printing any new events, so a
            # line starts on a clean line, never on the spinner's tail.
            sys.stdout.write("\r" + " " * 60 + "\r")
            try:
                had_events, _identity = _follow_once(cursor_path, watch=True, state=watch_state)
            except KeyboardInterrupt:
                sys.stdout.write("\n")
                return 0
            if not had_events:
                # Nothing new this refresh: show a spinner that the stream is
                # alive, and clear it again before the next batch.
                sys.stdout.write(f"\rdev-org follow: waiting {next(spin)}")
                sys.stdout.flush()
            time.sleep(interval)
    _follow_once(cursor_path)
    return 0


def _follow_default_reader() -> str:
    """A per-process reader id, so each shell/pane keeps its own cursor.

    The cursor is per-reader (#302): the tmux pane and the operator's shell
    must not share one cursor file, or whichever refreshes second consumes
    the events the other would see. The reader id defaults to the process id;
    an explicit ``--cursor <id>`` overrides it for a stable reader (a pane).
    """
    return str(os.getpid())


#: The identity of the last step a live ``--watch`` refresh printed, so a
#: refresh whose last step is the same (only the poll count/time advanced) can
#: update that line in place instead of appending a new one.
_follow_last_identity: contextvars.ContextVar[tuple[object, ...] | None] = contextvars.ContextVar(
    "_follow_last_identity", default=None
)


@dataclasses.dataclass
class _FollowWatchState:
    """The live ``--watch`` view.

    It records whether the summary was shown, and how many rendered lines are
    currently on screen.

    ``--watch`` must not grow the terminal (issue #302 follow-up): it shows the
    summary once, then updates the last step's line in place as it advances,
    and only a genuinely new distinct step appends a new line. Keeping the
    summary flag and the on-screen line count in one object lets the render
    rewrite exactly the block it drew, so a refresh never leaves orphaned lines
    or repeats the summary.
    """

    summary_shown: bool = False
    lines_shown: int = 0


def _follow_cursor_path(reader: str) -> pathlib.Path:
    """The cursor file for one reader: ``follow-cursor.<reader>``."""
    return CONFIG_DIR / f"follow-cursor.{reader}"


def _follow_once(
    cursor_path: pathlib.Path, *, watch: bool = False, state: _FollowWatchState | None = None
) -> tuple[bool, tuple[object, ...] | None]:
    """One follow refresh for one reader's cursor.

    Returns ``(had_events, identity)``: whether new events were shown, and the
    identity of the last rendered step (or None). The live ``--watch`` loop
    uses ``identity`` to update the last line in place when only the poll
    count/time of the same step changed, instead of appending a new line every
    refresh (issue #302 follow-up).
    """
    cursor = _read_follow_cursor_path(cursor_path)
    batch = _durable_follow_batch(cursor)
    if batch is None:
        # No durable log: fall back to the temporary trace and say so.
        trace = CONFIG_DIR / "follow.jsonl"
        store = InMemoryStore()
        loaded = _load_trace(trace, store)
        if not loaded:
            print("dev-org follow: no events yet (durable log unreachable, trace empty).")  # noqa: T201
            return False, None
        print("dev-org follow: durable log unreachable; showing the temporary trace (partial history).")  # noqa: T201
        rows = WorkView(store=store).snapshot()
        if not rows:
            print(f"dev-org follow: read {loaded} trace events but no work rows; nothing to show")  # noqa: T201
            return False, None
        for row in rows:
            print(  # noqa: T201
                f"  {row['task_id']} [{row['status']}] {row['last_verified_progress'] or 'no progress'}"
            )
        return False, None
    events, latest, started_fresh = batch
    if not events:
        if started_fresh:
            print("dev-org follow: the event log is empty.")  # noqa: T201
        return False, None
    identity = _print_follow_batch(events, started_fresh=started_fresh, watch=watch, state=state)
    _write_follow_cursor_path(cursor_path, latest)
    return True, identity


def _print_follow_batch(
    events: list[Event],
    *,
    started_fresh: bool,
    watch: bool = False,
    state: _FollowWatchState | None = None,
) -> tuple[object, ...] | None:
    """Print one batch's distinct steps; return the last step's identity.

    In live (watch) mode the terminal must not grow (issue #302 follow-up):
    the summary line is printed once, and a continuation of the same step
    (only its poll count/time advanced) rewrites that line in place instead
    of appending a new one. Only a genuinely new distinct step appends a
    line. ``state`` carries the summary flag and the last drawn line width so
    a refresh rewrites exactly what it drew. In a one-shot (non-watch) run the
    summary is printed every batch, which is the historical behaviour the
    documented-command tests pin.
    """
    what = "in the organisation log" if started_fresh else "new since the last refresh"
    steps = _collapse_steps(events)
    identity = steps[-1].identity if steps else None
    lines = _render_follow_lines(events)
    if not watch:
        print(f"dev-org follow: {len(events)} event(s) {what} ({len(steps)} distinct step(s))")  # noqa: T201
        for line in lines:
            print(line)  # noqa: T201
        return identity

    # Live mode: show the summary once, then keep the last line in place as it
    # advances. The foreground loop clears the spinner line before each refresh,
    # so the summary is the first thing an empty terminal shows.
    if state is None:
        state = _FollowWatchState()
    if not state.summary_shown:
        print(f"dev-org follow: {len(events)} event(s) {what} ({len(steps)} distinct step(s))")  # noqa: T201
        state.summary_shown = True
    if identity is not None and identity == _follow_last_identity.get() and lines:
        # A continuation of the step already on screen: rewrite its line in
        # place, padding with spaces so a shorter new line cannot leave stale
        # trailing characters from the longer previous one.
        new_line = lines[-1]
        pad = max(0, state.lines_shown - len(new_line))
        sys.stdout.write("\r" + new_line + " " * pad + "\r")
        sys.stdout.flush()
        state.lines_shown = len(new_line)
    else:
        for line in lines:
            print(line)  # noqa: T201
        state.lines_shown = len(lines[-1]) if lines else 0
        _follow_last_identity.set(identity)
    return identity


def _follow_lookback(*, task: str | None, since: str | None, until: str | None) -> int:
    """Show one delivery's (or a time window's) distinct steps, in order (#199).

    Looks back into the durable log read-only: a ``--task`` reads that
    delivery's whole history; a time range filters the whole log. Either way
    the events are collapsed to their distinct steps (repeated identical poll
    rows fold into one) and printed in order — the truthful backward look the
    live stream does not provide. Nothing here changes the board, the store, or
    the work.
    """
    store = _durable_store(read_only=True)
    if store is None:
        print("dev-org follow: durable log unreachable; nothing to show.")  # noqa: T201
        return 0
    events = store.events_for_task(task) if task else store.all_events()
    if since or until:
        t0 = _parse_ts(since) if since else None
        t1 = _parse_ts(until) if until else None
        events = [e for e in events if _in_time_range(e, t0, t1)]
    steps = _collapse_steps(events)
    if not steps:
        scope = f"for {task}" if task else "in that range"
        print(f"dev-org follow: no events {scope}.")  # noqa: T201
        return 0
    if task:
        print(f"dev-org follow: {len(steps)} distinct step(s) for {task}")  # noqa: T201
    else:
        print(  # noqa: T201
            f"dev-org follow: {len(steps)} distinct step(s)"
            + (f" from {since}" if since else "")
            + (f" to {until}" if until else "")
        )
    for line in _render_follow_lines(events):
        print(line)  # noqa: T201
    return 0


def _in_time_range(event: Event, since: datetime | None, until: datetime | None) -> bool:
    """Whether an event falls in the requested backward-look window."""
    at = event.occurred_at or event.recorded_at
    if at is None:
        return False
    if since and at < since:
        return False
    return not (until and at > until)


def workload(args: argparse.Namespace) -> int:
    """Show workload by role and by agent, from the durable log (issue #97).

    Groups every stored attempt under its role and agent (set by the caller
    on dispatch and handover) and counts each status, so an operator sees
    how much work several agents sharing a role carry, and what one agent
    with several roles holds — including handed-over work. The rows come
    from the stored attempts' own role, agent, and status (issue #97's data
    basis), never from guessing; an unknown identity keeps its defaults and
    is shown as such.
    """
    del args
    store = _durable_store(read_only=True)
    if store is None:
        print("dev-org workload: durable log unreachable; nothing to show.")  # noqa: T201
        return 0
    rows = WorkView(store=store).workload()
    if not rows:
        print("dev-org workload: no attempts recorded yet.")  # noqa: T201
        return 0
    print(f"dev-org workload: {len(rows)} role/agent group(s)")  # noqa: T201
    for row in rows:
        statuses = row["statuses"]
        counts = " ".join(f"{k}={v}" for k, v in statuses.items()) if isinstance(statuses, dict) else ""
        print(  # noqa: T201
            f"  {row['role']}/{row['agent_id']:<12} total={row['total']} "
            f"handed_over={row['handed_over']} [{counts}]"
        )
    return 0


def compare(args: argparse.Namespace) -> int:
    """Compare actors by workload measures, with the basis stated (issue #98).

    Renders each actor's volume, priority split, mean queue wait, and the
    complexity proxy (files changed per issue), separating activity from
    quality (A31). ``--hide`` drops a measure from every row without
    implying it is zero: the column is simply absent, and the basis line
    says what was hidden. Missing data is shown as unknown (None), never
    as zero.
    """
    hide = args.hide.split(",") if args.hide else []
    del args
    store = _durable_store(read_only=True)
    if store is None:
        print("dev-org compare: durable log unreachable; nothing to show.")  # noqa: T201
        return 0
    rows = WorkView(store=store).compare()
    if not rows:
        print("dev-org compare: no actors recorded yet.")  # noqa: T201
        return 0
    hidden = sorted(set(hide) & {"volume", "priority", "wait", "complexity", "quality"})
    print(f"dev-org compare: {len(rows)} actor(s){' (hidden: ' + ', '.join(hidden) + ')' if hidden else ''}")  # noqa: T201
    for row in rows:
        roles = row["roles"]
        roles_text = ",".join(roles) if isinstance(roles, list) else ""
        parts: list[str] = [f"agent={row['agent_id']}", f"roles={roles_text}"]
        if "volume" not in hidden:
            parts.append(f"volume={row['volume']}")
        if "priority" not in hidden:
            prio = row["by_priority"]
            p0 = prio["P0"] if isinstance(prio, dict) else "?"
            p1 = prio["P1"] if isinstance(prio, dict) else "?"
            p2 = prio["P2"] if isinstance(prio, dict) else "?"
            parts.append(f"P0={p0} P1={p1} P2={p2}")
        if "wait" not in hidden:
            wait = row["wait_seconds"]
            parts.append(f"wait={wait}s" if wait is not None else "wait=unknown")
        if "complexity" not in hidden:
            files = row["files_per_issue"]
            parts.append(f"files/issue={files}" if files is not None else "files/issue=unknown")
        if "quality" not in hidden:
            parts.append(f"done={row['completed']} fail/interrupt={row['failed_or_interrupted']}")
        print(f"  {' | '.join(parts)}")  # noqa: T201
    print(f"  basis: {rows[0]['basis']}")  # noqa: T201
    return 0


def completion(args: argparse.Namespace) -> int:
    """Print a shell completion script for bash or zsh (t-GH-202).

    ``dev-org completion bash`` prints a ``complete`` function to install with
    ``eval "$(dev-org completion bash)"`` in the shell's rc file. The script
    is generated from the same command-and-option table the parser reads, so
    the words it completes are always the options ``--help`` documents — the
    two cannot drift. It is a view over the command surface; nothing here
    touches the board or the work.
    """
    print(completion_script(args.shell).rstrip("\n"))  # noqa: T201
    return 0


def message(args: argparse.Namespace) -> int:
    """Send a question, answer, or handover through the worker channel (#99).

    Writes the message to the task's event log (A53: it appears on the
    task's timeline) and delivers it to the recipient's session through the
    engine's ``deliver_message`` contract. ``--kind`` is ``question``,
    ``answer``, or ``handover``; an answer takes ``--reply-to`` (the
    question's message id) so the thread is traceable. A delivery failure
    never fails the channel: the event is the record.
    """
    task_id = args.task_id or ""
    sender = args.from_role or "operator"
    recipient = args.to_role or "worker"
    text = args.text or ""
    kind = args.kind or "question"
    reply_to = args.reply_to
    del args
    store = _durable_store()
    if store is None:
        print("dev-org message: durable log unreachable; nothing to send.")  # noqa: T201
        return 0
    task = store.get_task(task_id)
    if task is None:
        print(f"dev-org message: no task {task_id} in the durable log.")  # noqa: T201
        return 0
    channel = MessageChannel(store=store, sink=_delivery_sink())
    if kind == "answer" and reply_to:
        event = channel.answer(
            task=task, from_role=sender, to_role=recipient, text=text, question_id=reply_to
        )
    elif kind == "handover":
        print(  # noqa: T201
            "dev-org message: a handover needs the receiving engine; use the handover command"
        )
        return 1
    else:
        event = channel.ask(task=task, from_role=sender, to_role=recipient, text=text)
    print(f"dev-org message: {event.event_type} for {task_id} ({event.id}).")  # noqa: T201
    return 0


def send(args: argparse.Namespace) -> int:
    """Send a low-level message to a session or role (t-GH-209).

    ``session: send`` — the composing primitive over the durable channel
    (section 4.3): ``--to`` accepts a role address or a concrete session id
    (resolved to the role that owns it), ``--kind`` is ``question`` or
    ``answer`` (an answer takes ``--reply-to``). ``--sender-node`` and
    ``--recipient-node`` record the node each session runs on (issue #200).
    The message is idempotent by id and never changes ownership or mandate;
    the event is the record, so a stopped engine does not lose it.
    """
    task_id = args.task_id or ""
    from_role = args.from_role or "worker"
    to_address = args.to_address or ""
    kind = args.kind or "question"
    text = args.text or ""
    reply_to = args.reply_to
    del args
    store = _durable_store()
    if store is None:
        print("dev-org send: durable log unreachable; nothing to send.")  # noqa: T201
        return 0
    task = store.get_task(task_id)
    if task is None:
        print(f"dev-org send: no task {task_id} in the durable log.")  # noqa: T201
        return 0
    comm = SessionComms(store=store)
    try:
        event = comm.send(
            task=task,
            from_role=from_role,
            to_address=to_address,
            kind=kind,
            text=text,
            reply_to=reply_to,
        )
    except UnknownRoleError as error:
        print(f"dev-org send: {error}")  # noqa: T201
        return 1
    print(f"dev-org send: {event.event_type} {event.id} to {to_address}.")  # noqa: T201
    return 0


def inbox(args: argparse.Namespace) -> int:
    """A session reads its own durable message inbox (t-GH-209).

    ``session: receive / inbox`` — the durable messages addressed to a
    session's role, from the event log, oldest first. Content is untrusted
    (it never extends authority); only the task that actually depends on a
    message waits on it.
    """
    session_id = args.session_id or ""
    del args
    store = _durable_store(read_only=True)
    if store is None:
        print("dev-org inbox: durable log unreachable; nothing to show.")  # noqa: T201
        return 0
    comm = SessionComms(store=store)
    messages = comm.inbox(session_id=session_id)
    if not messages:
        print(f"dev-org inbox: no messages for {session_id}.")  # noqa: T201
        return 0
    print(f"dev-org inbox: {len(messages)} message(s) for {session_id}")  # noqa: T201
    for event in messages:
        payload = event.payload if isinstance(event.payload, dict) else {}
        sender = payload.get("from_role") or "-"
        text = str(payload.get("text") or "")[:80]
        print(f"  {event.event_type} {payload.get('message_id')} from {sender}: {text}")  # noqa: T201
    return 0


def roles_cmd(args: argparse.Namespace) -> int:
    """Resolve a role address to its current live sessions (t-GH-209).

    ``session: roles`` — the role-unambiguity step (specification section 2):
    a message reaches a role even when the worker holding it changes. A
    revoked session is no longer current and is excluded.
    """
    role = args.role or ""
    del args
    store = _durable_store(read_only=True)
    if store is None:
        print("dev-org roles: durable log unreachable; nothing to show.")  # noqa: T201
        return 0
    comm = SessionComms(store=store)
    sessions = comm.resolve(role=role)
    if not sessions:
        print(f"dev-org roles: no live session holds role {role}.")  # noqa: T201
        return 0
    print(f"dev-org roles: {len(sessions)} live session(s) for role {role}")  # noqa: T201
    for session in sessions:
        print(f"  {session.id} {session.actor_id} {session.client_type}")  # noqa: T201
    return 0


def thread(args: argparse.Namespace) -> int:
    """List an inspectable message thread by id (t-GH-209).

    ``session: thread`` — a question/answer/handover conversation, followed by
    its ``causation_id``/``in_reply_to`` chain, so an operator or a session can
    inspect a whole exchange as one reproducible thread.
    """
    thread_id = args.thread_id or ""
    del args
    store = _durable_store(read_only=True)
    if store is None:
        print("dev-org thread: durable log unreachable; nothing to show.")  # noqa: T201
        return 0
    comm = SessionComms(store=store)
    chain = comm.thread(thread_id=thread_id)
    if not chain:
        print(f"dev-org thread: no messages in thread {thread_id}.")  # noqa: T201
        return 0
    print(f"dev-org thread: {len(chain)} message(s) in thread {thread_id}")  # noqa: T201
    for event in chain:
        payload = event.payload if isinstance(event.payload, dict) else {}
        text = str(payload.get("text") or "")[:60]
        print(  # noqa: T201
            f"  {event.event_type} {payload.get('message_id')} "
            f"from {payload.get('from_role')} to {payload.get('to_role')}: {text}"
        )
    return 0


def knowledge(args: argparse.Namespace) -> int:
    """Share or query a durable knowledge item (t-GH-209).

    ``knowledge: share / query`` over the experience memory (section 8.6):
    ``share`` publishes a scoped fact or finding (``--scope``, ``--problem``,
    ``--approach``, and the scope's owner); ``query`` recalls role and project
    knowledge for a worker, with the timeline's access rules — a project the
    worker is not authorized for is refused (A56), never partially leaked.
    """
    store = _durable_store()
    if store is None:
        print("dev-org knowledge: durable log unreachable; nothing to do.")  # noqa: T201
        return 0
    comm = SessionComms(store=store)
    if (args.action or "query") == "share":
        record = comm.share(
            proposal=KnowledgeProposal(
                scope=(args.scope or "project"),
                problem=args.problem or "",
                approach=args.approach or "",
                task_id=args.task_id or "",
                responsible=args.responsible or "worker",
                role_id=args.role_id,
                project_id=args.project_id,
                component=args.component,
                worker_id=args.worker_id,
            )
        )
        print(f"dev-org knowledge: shared {record.id} ({record.scope}) for task {record.task_id}.")  # noqa: T201
        return 0
    try:
        retrieval = comm.query(
            roles=frozenset({args.role or "worker"}),
            project_id=args.project_id,
            authorized_projects=(
                frozenset(p for p in args.authorized_projects.split(",") if p)
                if args.authorized_projects
                else frozenset()
            ),
        )
    except ScopeRefusedError as error:
        print(f"dev-org knowledge: {error}")  # noqa: T201
        return 1
    records = (
        list(retrieval.role_records) + list(retrieval.project_records) + list(retrieval.organization_records)
    )
    if not records:
        print(f"dev-org knowledge: no records for role {args.role or 'worker'}.")  # noqa: T201
        return 0
    print(f"dev-org knowledge: {len(records)} record(s) for role {args.role or 'worker'}")  # noqa: T201
    for record in records:
        scope = record.scope
        print(f"  {scope} {record.problem}: {record.approach[:60]}")  # noqa: T201
    return 0


def cooperate(args: argparse.Namespace) -> int:
    """Run one composed cooperation recipe and print its evidence (t-GH-209).

    ``compose: cooperate`` — the composed primitive: role A (on a session and
    node) asks role B (on another session and node), B reads and answers, and
    a lesson is shared into the experience memory. The printed evidence — the
    message ids, delivery statuses, the thread, and the shared knowledge —
    lets the whole cooperation be reproduced and verified, not assumed.
    """
    store = _durable_store()
    if store is None:
        print("dev-org cooperate: durable log unreachable; nothing to do.")  # noqa: T201
        return 0
    task_id = args.task_id or ""
    task = store.get_task(task_id)
    if task is None:
        print(f"dev-org cooperate: no task {task_id} in the durable log.")  # noqa: T201
        return 0
    comm = SessionComms(store=store)
    evidence = comm.cooperate(
        task=task,
        asker_role=args.asker_role or "worker",
        asker_session_id=args.asker_session or "",
        answerer_role=args.answerer_role or "maintainer",
        answerer_session_id=args.answerer_session or "",
        question=args.question or "",
        answer=args.answer or "",
        knowledge_problem=args.knowledge_problem or "",
        knowledge_approach=args.knowledge_approach or "",
        node_a=args.node_a or "node-local",
        node_b=args.node_b or "node-local",
    )
    print(  # noqa: T201
        f"dev-org cooperate: {evidence['question_id']} -> {evidence['answer_id']}"
    )
    print(f"  statuses: {evidence['statuses']}")  # noqa: T201
    print(f"  thread: {evidence['thread']}")  # noqa: T201
    print(f"  shared knowledge: {evidence['knowledge_id']}")  # noqa: T201
    return 0


def sessions_cmd(args: argparse.Namespace) -> int:
    """Register or revoke a client session (issue #96, A76).

    ``dev-org sessions register --actor <id> --client <type>`` issues one
    new session for the actor and client (dashboard, mcp, or voice) and
    prints its id; ``dev-org sessions revoke --session <id>`` revokes it so
    later calls are denied immediately. Each registration is a fresh session
    id, so one actor on several clients has separately revocable sessions.
    """
    if _gate_privileged("sessions"):
        return 1
    action = args.sessions_action or "list"
    actor_id = args.actor_id or ""
    client_type = args.client_type or ""
    session_id = args.session_id or ""
    del args
    store = _durable_store()
    if store is None:
        print("dev-org sessions: durable log unreachable.")  # noqa: T201
        return 0
    registry = SessionRegistry(store=store)
    if action == "register":
        session = registry.register(
            actor_id=actor_id or "human-1",
            actor_type="human",
            client_type=client_type or "mcp",
            organization_id="o-1",
            project_id="p-1",
            role="owner",
        )
        print(f"dev-org sessions: registered {session.client_type} session {session.id}")  # noqa: T201
        return 0
    if action == "revoke":
        revoked = registry.revoke(session_id)
        if revoked:
            print(f"dev-org sessions: revoked {session_id}")  # noqa: T201
        else:
            print(f"dev-org sessions: no live session {session_id}")  # noqa: T201
        return 0
    rows = registry.sessions_for(actor_id)
    if not rows:
        print(f"dev-org sessions: no sessions for {actor_id}")  # noqa: T201
        return 0
    for s in rows:
        state = "revoked" if s.revoked else "live"
        print(f"  {s.id} {s.client_type} {state}")  # noqa: T201
    return 0


def _delivery_sink() -> OpenCodeApcAdapter | None:
    """The delivery sink for channel messages (best-effort).

    The engine adapter's ``deliver_message`` carries a message to a running
    session (OpenCode via steer); the caller (the CLI) chooses the engine,
    per ADR-DEV-012. The adapter needs no session id at construction: the
    channel passes the recipient's session id as ``recipient``.
    """
    try:
        return OpenCodeApcAdapter(model=_engine_model())
    except Exception:  # noqa: BLE001 - a missing sink never fails the channel
        return None


def _gate_privileged(command: str) -> bool:
    """Refuse a privileged command outside its mandate; True when it was refused.

    The profile mechanism (issue #211): the same program never grants a
    privileged command to a context that lacks the mandate to hold it. A
    session trying ``deliver`` or ``work``, or a node trying the hub's
    durable-log recovery, is refused with the mandate reason naming the command
    and the context. An unverifiable context (no explicit node/session token)
    is left to the command's own store fallback, so the read views the
    documentation shows keep their established degraded output; it is never
    treated as the hub.
    """
    try:
        profile = resolve_profile()
    except ProfileError:
        return False  # unverifiable: no explicit node/session mandate to gate on
    if allowed(profile, command):
        return False
    print(f"dev-org {command}: {mandate_reason(profile, command)}")  # noqa: T201
    return True


def _resolved_context() -> str:
    """The resolved context profile as text, or the concrete refusal reason.

    Called at startup so the program always knows its context and never
    quietly defaults to the hub: an unverifiable context is reported as such
    (a concrete diagnostic), and a verified context names the profile. The
    read/trace views still degrade gracefully through their store fallback, but
    the hub's authority is never assumed.
    """
    try:
        profile = resolve_profile()
    except ProfileError as error:
        return f"unverifiable: {error}"
    return f"{profile}"


def _durable_store(*, read_only: bool = False) -> PostgresStore | None:
    """A PostgresStore on the durable log; None when it is unreachable.

    ``read_only`` (true for the pure observer commands ``workload`` and
    ``compare``) constructs a store that performs no DDL, so the read path
    never creates tables or recreates the append-only trigger — reads do not
    mutate the schema (issue #169). A write path keeps the default and owns
    schema initialization on its fresh connection.

    Direct durable-store reach is hub-only (issue #211, specification 7.1):
    without believable hub credentials (an explicit store DSN plus a control
    credential) this helper refuses — it returns None and never opens a
    database connection — so a node or session context cannot reach the store
    at all and must go through the control-plane API instead.
    """
    if not hub_credentialed():
        return None
    try:
        dsn = os.environ.get("DEVORG_PG_DSN", DEFAULT_HUB_DSN)
        conn = psycopg.connect(dsn)
        return PostgresStore(conn, read_only=read_only)
    except Exception:  # noqa: BLE001 - no durable log reachable
        return None


def reconstruct(args: argparse.Namespace) -> int:
    """Re-append events from the JSONL trace into the durable log (#154).

    Restores or completes an operator's scrollback. The durable event log is
    append-only (a DELETE is refused at the storage layer), so the only way
    history returns once lost is by re-reading its source and appending. The
    trace is re-read and each event appended with a stable id, so the command
    is idempotent: running it again never duplicates an event already in the
    log. It never deletes anything; reconstruction only adds.

    It is an operator recovery action (section 3): it only appends to the
    durable log and never touches the board or the work.
    """
    if _gate_privileged("reconstruct"):
        return 1
    del args
    trace = CONFIG_DIR / "follow.jsonl"
    # Direct durable-store reach is hub-only (issue #211): without believable
    # hub credentials this operator-recovery action refuses to connect at all.
    if not hub_credentialed():
        print(  # noqa: T201
            "dev-org reconstruct: durable log unreachable; nothing could be reconstructed"
        )
        return 0
    try:
        dsn = os.environ.get("DEVORG_PG_DSN", DEFAULT_HUB_DSN)
        conn = psycopg.connect(dsn)
    except Exception:  # noqa: BLE001 - no durable log reachable
        print(  # noqa: T201
            "dev-org reconstruct: durable log unreachable; nothing could be reconstructed"
        )
        return 0
    try:
        store = PostgresStore(conn)
        records = _read_trace_records(trace)
        events = [
            # Each trace record names the run identity it describes (or is
            # task-scoped when it has none); reconstruction preserves that so
            # an attempt's history is rebuilt under its own attempt (issue
            # #193), never mixed into the whole task.
            _event_from_trace(
                r,
                task_id=str(r.get("task_id") or ""),
                attempt_id=str(r.get("attempt_id") or ""),
            )
            for r in records
            if r.get("task_id") is not None
        ]
        appended = store.reconstruct_events(events)
        total = len(events)
    except Exception:  # noqa: BLE001 - a reconstruction must never crash the CLI
        conn.close()
        print("dev-org reconstruct: could not read the trace; nothing reconstructed")  # noqa: T201
        return 0
    else:
        conn.close()
    print(  # noqa: T201
        f"dev-org reconstruct: appended {appended} event(s) from {total} trace record(s) "
        f"({total - appended} already present, skipped)"
    )
    return 0


def session(args: argparse.Namespace) -> int:
    """Drill into one delivery's engine session and see its history (#155).

    Reads the engine's own session store read-only and prints the session's
    transcript — the user mandate, the assistant's text, the tool calls — so
    an operator sees the delivery the way the engine experienced it,
    scrollable back. The session id for a task comes from the durable log's
    ``session.started`` event payload (``engine_session_id``, the authoritative
    task -> session mapping); the store is opened read-only, so the engine's
    ACP stdio is never disturbed.

    The read is scoped by identity and project: the caller must present an
    identity and a project (``--actor``, ``--project``, ``--role``,
    ``--org``), and a caller whose project is outside the task's own recorded
    scope is denied. An engine with no transcript surface (a second engine
    that only runs deliveries, not history) reports that explicitly as
    unavailable rather than printing an empty transcript.

    It is a read-only view (section 3): nothing here changes the board, the
    store, or the work.
    """
    task_id = args.task_id or ""
    attempt_id = args.attempt_id or ""
    record = _session_record_for_task(task_id, attempt_id or None)
    if not record or not record.get("session_id"):
        suffix = f" attempt {attempt_id} for" if attempt_id else "for"
        print(f"dev-org session: no engine session recorded {suffix} task {task_id}.")  # noqa: T201
        return 0
    if not transcript_supported(str(record["engine"])):
        # A second engine that cannot serve history must not masquerade as an
        # empty success; it reports its missing surface explicitly.
        print(  # noqa: T201
            f"dev-org session: transcript unavailable (offline) for engine {record['engine']}."
        )
        return 2
    scope = _session_caller_scope(args)
    del args
    if scope is None:
        return 1  # the refusal message is already printed
    if not _in_task_scope(scope, record):
        print(  # noqa: T201
            f"dev-org session: denied: caller {scope.actor_id} is outside the "
            f"project scope of task {task_id}."
        )
        return 1
    # The store path comes from the engine surface (ADR-DEV-015), never from
    # this command hardcoding the engine's storage location.
    history = SessionHistory(store=opencode_session_store())
    for line in history.render(cast("str", record["session_id"])):
        print(line)  # noqa: T201
    return 0


def steer(args: argparse.Namespace) -> int:  # noqa: PLR0911 - the mandate gate is a legit refusal branch
    """Send a prompt into a running delivery session to debug and steer (#156).

    Delivers the operator's text to the engine session for a task through
    opencode's own HTTP synthetic-input API (delivery ``steer``) — the same
    in-band channel the engine itself uses — so the running session receives
    it without a second ACP connection (which opencode refuses while a
    prompt is active). The session id comes from the durable log's
    ``session.started`` event; the message is reported by its admitted id,
    or the concrete failure is named. Nothing here touches the engine's ACP
    stdio.

    Steering is gated (t-GH-194): the caller must present a verified
    identity whose project scope covers the task, and must hold a role that
    can write to a live session. A read-only operator (a role with only read
    access, such as an observer, or any client without the required scope) is
    refused before any engine write. Each authorized steer leaves admission
    and consumption evidence in the durable log, attributed to the operator,
    the session, and the task.
    """
    task_id = args.task_id or ""
    text = args.text or ""
    attempt_id = args.attempt_id or ""
    # Steering is the operator's hub mandate (issue #211): a node can steer a
    # delivery it runs, but a session never can — refused with the mandate reason
    # before any session write.
    if _gate_privileged("steer"):
        return 1
    record = _session_record_for_task(task_id, attempt_id or None)
    if not record or not record.get("session_id"):
        del args
        suffix = f" attempt {attempt_id} for" if attempt_id else "for"
        print(f"dev-org steer: no engine session recorded {suffix} task {task_id}.")  # noqa: T201
        return 0
    # 1. verified identity and project scope, before any engine session write.
    scope = _operator_scope(args, verb="steer")
    if scope is None:
        return 1  # the refusal message is already printed
    if not _in_task_scope(scope, record):
        print(  # noqa: T201
            f"dev-org steer: denied: caller {scope.actor_id} is outside the project scope of task {task_id}."
        )
        return 1
    # 2. a read-only operator cannot steer: the role must be able to write.
    if not _can_steer(scope.role):
        print(  # noqa: T201
            f"dev-org steer: denied: role {scope.role} is read-only and cannot steer a session."
        )
        return 1
    session_id = str(record["session_id"])
    try:
        message_id = SessionSteer().steer(session_id=session_id, text=text)
    except SteerError as error:
        print(f"dev-org steer: {error}")  # noqa: T201
        return 1
    # 3. admission (the server receipt) and consumption evidence, attributed
    #    to the operator and the session, appended to the durable log.
    _record_steer_evidence(
        record,
        scope=scope,
        message_id=message_id,
        task_id=task_id,
        attempt_id=attempt_id,
    )
    print(f"dev-org steer: delivered to {session_id} (message {message_id}).")  # noqa: T201
    return 0


def _can_steer(role: str) -> bool:
    """Whether a verified role may send operator input into a live session.

    Steering is a write to a running session (section 8.9, A83): reads are
    never write authority. Only a role whose access level reaches work (an
    operator, approver, or worker) may steer; a role with only read access
    (an observer, or an unknown role) is refused before any engine write.
    """
    return role_access_level(role) in (AccessLevel.WORK, AccessLevel.ADMIN)


def _record_steer_evidence(
    record: dict[str, object],
    *,
    scope: PrincipalContext,
    message_id: str,
    task_id: str,
    attempt_id: str,
) -> None:
    """Append admission and consumption evidence for one steer to the durable log.

    Admission evidence is the server's receipt (``message_id``); consumption
    evidence is a distinct ``steer.consumed`` event on the same timeline
    (section 8.9: a receipt proves admission, a distinct event proves
    consumption). Both are attributed to the operator (actor id + role), the
    session, and the task, and are best-effort: an unreachable durable log
    never fails the already-performed steer, but the receipt it reflects was
    still the engine's own admission.
    """
    now = datetime.now(UTC)
    target: dict[str, object] = {
        "organization_id": str(record.get("organization_id") or scope.organization_id),
        "project_id": str(record.get("project_id") or scope.project_id),
        "task_id": task_id,
        "attempt_id": attempt_id,
        "session_id": str(record.get("session_id") or ""),
    }
    for event_type in ("steer.admitted", "steer.consumed"):
        _append_steer_event(
            _steer_event(
                event_type=event_type,
                target=target,
                scope=scope,
                message_id=message_id,
                now=now,
            )
        )


def _steer_event(
    *,
    event_type: str,
    target: dict[str, object],
    scope: PrincipalContext,
    message_id: str,
    now: datetime,
) -> Event:
    """One durable steer-evidence event, attributed to operator and session."""
    return Event(
        id=f"ev-{uuid.uuid4().hex[:12]}",
        event_type=event_type,
        organization_id=str(target["organization_id"]),
        project_id=str(target["project_id"]),
        task_id=str(target["task_id"]),
        attempt_id=str(target["attempt_id"]) or None,
        source="steer",
        occurred_at=now,
        recorded_at=now,
        payload={
            "actor_id": scope.actor_id,
            "role": scope.role,
            "session_id": str(target["session_id"]),
            "message_id": message_id,
        },
    )


def _append_steer_event(event: Event) -> None:
    """Best-effort durable append of one steer-evidence event.

    A failure to reach the durable log never fails the steer; the event is
    dropped silently like the delivery sink's other best-effort writes, so
    the CLI keeps working offline.
    """
    store = _durable_store()
    if store is None:
        return
    try:
        store.append_event(event)
    except Exception:  # noqa: BLE001 - a durable-log write never fails the CLI
        return


def _session_id_for_attempt(events: list[Event], task_id: str, attempt_id: str | None = None) -> str | None:
    """The engine session id of the newest matching ``session.started`` event.

    A pure scan over events so the attempt-selection rule is unit-testable
    (issue #193). Without ``attempt_id`` the newest session for the task wins;
    with it, events not tagged with that run identity are skipped, so a prior
    attempt's own session can be selected even after a later one exists.
    """
    for event in reversed(events):
        if event.event_type != "session.started" or event.task_id != task_id:
            continue
        if attempt_id and event.attempt_id != attempt_id:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        session_id = payload.get("engine_session_id")
        if isinstance(session_id, str) and session_id:
            return session_id
    return None


def _session_record_for_task(task_id: str, attempt_id: str | None = None) -> dict[str, object] | None:
    """The session id, engine, and scope recorded for a task (durable log).

    The newest ``session.started`` event for the task is the authoritative
    task -> session mapping: it carries the engine's session id, the engine
    that ran the delivery (the event's ``source``), and the task's own
    organization and project scope. None when the durable log is unreachable
    or the task has no recorded session, so the caller reports that honestly.
    When ``attempt_id`` is given, only that run identity's events are
    considered, so a prior attempt's own session and scope can be selected
    (issue #193), the same rule ``_session_id_for_attempt`` applies.
    """
    events = _durable_events()
    if not events:
        return None
    for event in reversed(events):
        if event.event_type != "session.started" or event.task_id != task_id:
            continue
        if attempt_id and event.attempt_id != attempt_id:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        session_id = payload.get("engine_session_id")
        if not (isinstance(session_id, str) and session_id):
            continue
        return {
            "session_id": session_id,
            "engine": event.source or "acp",
            "organization_id": event.organization_id,
            "project_id": event.project_id,
        }
    return None


def _operator_scope(args: argparse.Namespace, *, verb: str) -> PrincipalContext | None:
    """Verify the ---actor/---project identity and project scope for a command.

    The operator surfaces (transcript read, steering) require a caller who
    presents a verified identity and a project scope (section 3.2). Returns
    the verified context, or None after printing an explicit refusal; a
    caller who brings no identity, or an identity the verifier does not
    accept, is denied. ``verb`` names the commanding surface in the refusal.
    """
    claims: dict[str, object] = {
        "actor_id": args.actor_id or "",
        "organization_id": args.organization_id or "",
        "project_id": args.project_id or "",
        "role": args.role or "operator",
        "actor_type": "human",
        "verified": True,
    }
    try:
        return verify_identity(claims)
    except IdentityDeniedError as error:
        print(f"dev-org {verb}: denied: {error}")  # noqa: T201
        return None


def _session_caller_scope(args: argparse.Namespace) -> PrincipalContext | None:
    """Verify the session ---actor/---project identity and project scope."""
    return _operator_scope(args, verb="session")


def _in_task_scope(scope: PrincipalContext, record: dict[str, object]) -> bool:
    """Whether a verified caller may read this task's transcript.

    The caller's project scope must cover the task's own recorded scope; a
    caller outside it is denied. When the task's scope was not recorded, an
    empty comparison refuses every caller, so an unscoped read is never
    granted by guessing.
    """
    return scope.in_scope(
        organization_id=str(record.get("organization_id") or ""),
        project_id=str(record.get("project_id") or ""),
    )


def _read_trace_records(trace: pathlib.Path) -> list[dict[str, object]]:
    """Every well-formed JSONL record in the trace; malformed lines are skipped."""
    records: list[dict[str, object]] = []
    try:
        lines = trace.read_text(encoding="utf-8").splitlines()
    except OSError:
        return records
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def _durable_events() -> list[Event] | None:
    """Every event in the durable log, in order; None when unreachable.

    The durable log (issue #90) is the authoritative history. When the
    database cannot be reached, None is returned so the caller falls back
    honestly instead of pretending to a full history.

    Direct durable-store reach is hub-only (issue #211): without believable hub
    credentials nothing is read here at all — a node or session context is
    refused before any connection.
    """
    if not hub_credentialed():
        return None
    try:
        dsn = os.environ.get("DEVORG_PG_DSN", DEFAULT_HUB_DSN)
        conn = psycopg.connect(dsn)
        store = PostgresStore(conn, read_only=True)
    except Exception:  # noqa: BLE001 - no durable log reachable
        return None
    try:
        events = store.all_events()
    except Exception:  # noqa: BLE001 - a read failure is a fallback, not an error
        conn.close()
        return None
    else:
        conn.close()
        return events


#: The largest number of events one ``follow`` refresh fetches (issue #169).
#: Bounding the batch keeps an observer refresh constant as history grows,
#: instead of re-reading the whole log on every render.
_FOLLOW_LIMIT = 200

#: Where ``follow`` remembers the last sequence number it streamed, so the
#: next refresh continues from the cursor rather than from the start.
_FOLLOW_CURSOR = CONFIG_DIR / "follow-cursor"


def _read_follow_cursor_path(cursor_path: pathlib.Path) -> int | None:
    """The last streamed sequence number for one reader; None on first run.

    A missing or unreadable cursor file means the reader has not streamed
    yet (or the log was reset), so ``follow`` seeds itself with the recent
    tail instead of reprinting the whole history.
    """
    try:
        text = cursor_path.read_text(encoding="utf-8").strip()
        return int(text)
    except OSError, ValueError:
        return None


def _write_follow_cursor_path(cursor_path: pathlib.Path, seq: int) -> None:
    """Remember the streamed high-water sequence for one reader.

    Best-effort: a cursor write failure never fails the read. The next
    refresh passes this as the sequence to continue after.
    """
    try:
        cursor_path.parent.mkdir(parents=True, exist_ok=True)
        cursor_path.write_text(str(seq), encoding="utf-8")
    except OSError:
        return


def _read_follow_cursor() -> int | None:
    """Backward-compatible cursor read from the legacy single file."""
    return _read_follow_cursor_path(_FOLLOW_CURSOR)


def _write_follow_cursor(seq: int) -> None:
    """Backward-compatible cursor write to the legacy single file."""
    _write_follow_cursor_path(_FOLLOW_CURSOR, seq)


def _durable_follow_batch(cursor: int | None) -> tuple[list[Event], int, bool] | None:
    """The bounded next batch of events and the new high-water sequence.

    Returns None when the durable log is unreachable, so ``follow`` falls back
    to the temporary trace. ``started_fresh`` is true when the operator's
    cursor was absent or the log was reset, meaning the returned batch is the
    recent tail (a seed) rather than only the newly-appended events. The query
    is bounded by ``_FOLLOW_LIMIT`` and the connection is read-only, so this
    never recreates the schema and fetches at most ``_FOLLOW_LIMIT`` rows per
    refresh regardless of how long the history has grown.
    """
    if not hub_credentialed():
        return None  # direct-store reach is hub-only (issue #211)
    try:
        dsn = os.environ.get("DEVORG_PG_DSN", DEFAULT_HUB_DSN)
        conn = psycopg.connect(dsn)
        store = PostgresStore(conn, read_only=True)
    except Exception:  # noqa: BLE001 - no durable log reachable
        return None
    try:
        latest = store.latest_seq()
        if cursor is None:
            cursor = 0
        started_fresh = cursor <= 0 or cursor > latest
        # Seed with the recent tail on a fresh/reset log; continue from the
        # operator's cursor otherwise.
        after_seq = max(latest - _FOLLOW_LIMIT, 0) if started_fresh else cursor
        events = store.events_after(after_seq, limit=_FOLLOW_LIMIT)
    except Exception:  # noqa: BLE001 - a read failure is a fallback, not an error
        conn.close()
        return None
    else:
        conn.close()
        return events, latest, started_fresh


@dataclass
class _FollowStep:
    """One throttled row of the follow stream: the distinct change and its repeats.

    Multiple consecutive ``task.progress`` poll rows that observed the same
    working tree collapse into one row, so the operator sees the distinct
    steps of a delivery instead of the engine's ~5 s poll noise. The raw
    event log still keeps every event; this is only the human view (issue
    #199).
    """

    identity: tuple[object, ...]
    event_type: str
    task_id: str | None
    attempt_id: str | None
    source: str
    occurred_at: datetime | None
    last_occurred_at: datetime | None
    count: int
    insight: str


def _step_key(event: Event) -> tuple[object, ...]:
    """The throttling identity of one event; identical neighbours collapse.

    A ``task.progress`` poll row (``payload["files"]``) collapses with the
    next identical row of the same task — poll noise, not a new step. A
    commit is its own step (each commit is one real change); every other
    event is its own step. Two events that differ in identity are never
    merged.
    """
    payload = event.payload if isinstance(event.payload, dict) else {}
    if event.event_type == "task.progress":
        files = payload.get("files")
        if isinstance(files, list):
            return (event.event_type, event.task_id, ("files", tuple(sorted(str(f) for f in files))))
        commit = payload.get("commit")
        if isinstance(commit, str):
            return (event.event_type, event.task_id, ("commit", commit))
    return (event.event_type, event.task_id, event.id)


def _event_insight(event: Event) -> str:
    """The payload insight of one event, in the operator's words.

    Progress shows what the engine actually changed (files, then the commit
    subject) through the same description the work view uses; a session start
    is labelled so the stream is not a silent gap.
    """
    payload = event.payload if isinstance(event.payload, dict) else {}
    if event.event_type == "task.progress":
        return _describe_payload(payload)
    if event.event_type == "session.started":
        return "session started"
    text = payload.get("text")
    if isinstance(text, str) and text.strip():
        return f"{text.strip()[:120]}"
    return ""


def _collapse_steps(events: list[Event]) -> list[_FollowStep]:
    """Collapse consecutive identical poll rows into one step (issue #199).

    Each event becomes a step, except a ``task.progress``/``files`` row
    identical to its immediate predecessor, which is folded into it with a
    count. This is the throttle that keeps ~30 poll rows from flooding the
    view while the raw log still carries every event.
    """
    steps: list[_FollowStep] = []
    for event in events:
        key = _step_key(event)
        at = event.occurred_at or event.recorded_at
        if steps and steps[-1].identity == key:
            step = steps[-1]
            step.count += 1
            if at and (step.last_occurred_at is None or at > step.last_occurred_at):
                step.last_occurred_at = at
            continue
        steps.append(
            _FollowStep(
                identity=key,
                event_type=event.event_type,
                task_id=event.task_id,
                attempt_id=event.attempt_id,
                source=event.source,
                occurred_at=at,
                last_occurred_at=at,
                count=1,
                insight=_event_insight(event),
            )
        )
    return steps


def _follow_model_map(events: list[Event]) -> dict[tuple[str, str | None], str]:
    """The engine model per (task, attempt) from recorded session starts.

    The model an engine used to run a delivery lives in the ``session.started``
    event payload (issue #183); reading it back lets ``follow`` tell the same
    story as the tmux pane. Unknown string when a start is not in view.
    """
    models: dict[tuple[str, str | None], str] = {}
    for event in events:
        if event.event_type != "session.started" or not event.task_id:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        model = payload.get("model")
        if isinstance(model, str) and model:
            models[(event.task_id, event.attempt_id)] = model
    return models


def _render_follow_lines(events: list[Event]) -> list[str]:
    """The follow rows for events: throttled, with payload insight and identity.

    Renders the distinct steps (repeats collapsed), carrying on each row the
    moment, event type, task, attempt, engine/source, model, and the payload
    insight (files changed or commit subject). The engine/model/attempt
    identifiers match what the tmux pane shows, so the CLI and the pane tell
    the same story (issue #183, #199).
    """
    models = _follow_model_map(events)
    lines: list[str] = []
    for step in _collapse_steps(events):
        at = step.occurred_at
        time = at.strftime("%H:%M:%S") if at else "??:??:??"
        task = step.task_id or "-"
        attempt = step.attempt_id or "-"
        model = (models.get((step.task_id, step.attempt_id)) if step.task_id else None) or "-"
        count = f" x{step.count}" if step.count > 1 else ""
        parts = [
            f"{time}  ",
            f"{step.event_type:<20}",
            f"task={task:<14}",
            f"attempt={attempt:<24}",
            f"engine={step.source:<9}",
            f"model={model}",
        ]
        if step.insight:
            parts.append(f" {step.insight}")
        if count:
            parts.append(count)
        lines.append("  " + " ".join(parts))
    return lines


#: tmux status colours: green = working, yellow = stale/waiting, red = stopped.
_ANSI = {"green": "\033[32m", "yellow": "\033[33m", "red": "\033[31m", "off": "\033[0m"}


def _tmux_colour(row: dict[str, object]) -> str:
    """The tmux status colour for one work-view row, from its own data.

    A finished or failed attempt is red (stopped); a row whose last activity
    is older than the freshness window is yellow (waiting/stale); anything
    still moving is green. The colour is derived from WorkView's own status
    and staleness, never guessed (section 8.2).
    """
    if row["status"] in ("completed", "failed", "interrupted"):
        return "red"
    return "yellow" if row["stale"] else "green"


def tmux(args: argparse.Namespace) -> int:
    """Show dev-org's deliveries as a tmux group with status colours.

    Reads the same progress trace as ``dev-org follow``, but renders each
    active delivery as one row of a "dev-org" group with a colour: green =
    working, yellow = stale/waiting, red = stopped. Every row is prefixed
    ``devorg-`` so an operator can view the group together
    (``tmux list-sessions | grep devorg-``) — the same grouping idea as
    claude-voice's per-programme sessions, from dev-org's own data.

    With ``--apply``, real ``devorg-<task>`` tmux sessions are created or
    updated for each active delivery (issue #139), so the group is visible
    in ``tmux list-sessions`` itself — a view over the work view; the ACP
    engine's stdio channel is never touched.
    """
    trace = CONFIG_DIR / "follow.jsonl"
    store = InMemoryStore()
    loaded = _load_trace(trace, store)
    if not loaded:
        if args.apply:
            # Even with no trace, leftover devorg- sessions from finished
            # deliveries must be removed, or they would look "in flight"
            # forever (issue #216).
            removed = TmuxSessions(view_command=_tmux_view_command).remove_stale([])
            if removed:
                print(f"dev-org tmux: removed {len(removed)} ended delivery session(s).")  # noqa: T201
            else:
                print("dev-org tmux: no deliveries in flight right now.")  # noqa: T201
            return 0
        print("dev-org tmux: no deliveries in flight right now.")  # noqa: T201
        return 0
    rows = WorkView(store=store).snapshot()
    if not rows:
        print(f"dev-org tmux: read {loaded} trace events but no work rows; nothing to show")  # noqa: T201
        return 0
    if args.apply:
        names, diagnostics = _reconcile_tmux(rows)
        for diagnostic in diagnostics:
            print(f"dev-org tmux: {diagnostic}", file=sys.stderr)  # noqa: T201
        print(f"dev-org tmux: created/updated {len(names)} session(s): {', '.join(names)}")  # noqa: T201
        return 0
    print(f"dev-org tmux: {len(rows)} delivery(s) in the dev-org group")  # noqa: T201
    for row in rows:
        colour = _tmux_colour(row)
        name = f"devorg-{row['task_id']}"
        status = row["status"]
        progress = row["last_verified_progress"] or "no verified progress yet"
        print(  # noqa: T201
            f"{_ANSI[colour]}  {name} [{status}]{_ANSI['off']}\n      {row['title']}\n      {progress}"
        )
    return 0


def _load_trace(trace: pathlib.Path, store: InMemoryStore) -> int:
    """Load every JSON line of the trace into the store; return the count.

    A line carrying task/progress data becomes a Task (if new) and an
    Attempt (if new) plus one Event, so the work view has the objects it
    reads (section 8.2). Malformed or unknown lines are skipped, never
    treated as a fabricated result.
    """
    if not trace.exists():
        return 0
    count = 0
    try:
        lines = trace.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        count += _ingest_trace_record(record, store)
    return count


def _ingest_trace_record(record: dict[str, object], store: InMemoryStore) -> int:
    """Load one trace record into the store; 1 when it added an event."""
    task_id = str(record.get("task_id") or "")
    if not task_id:
        return 0
    if store.get_task(task_id) is None:
        store.save_task(
            Task(
                id=task_id,
                # The trace carries the task's own scope; nothing is invented.
                organization_id=str(record.get("organization_id") or ""),
                project_id=str(record.get("project_id") or ""),
                title=str(record.get("title") or task_id),
                priority="P2",
            )
        )
    attempt_id = record.get("attempt_id")
    if isinstance(attempt_id, str) and attempt_id:
        # The record names its own run identity (issue #193): give that run
        # its own attempt row so a retry/restart does not overwrite an
        # earlier attempt's history in the store.
        if store.get_attempt(attempt_id) is None:
            store.save_attempt(Attempt(id=attempt_id, task_id=task_id, status="running"))
    else:
        # A record without an attempt (a loop summary or a legacy line): fold
        # it into the task's most recent attempt when one exists, else keep
        # the task-scoped attempt as before.
        existing = store.attempts_for_task(task_id)
        if existing:
            attempt_id = existing[-1].id
        else:
            attempt_id = f"a-{task_id}"
            store.save_attempt(Attempt(id=attempt_id, task_id=task_id, status="running"))
    store.append_event(_event_from_trace(record, task_id=task_id, attempt_id=attempt_id))
    return 1


def _event_from_trace(record: dict[str, object], *, task_id: str, attempt_id: str) -> Event:
    """The Event model for one trace record (schema dev-org.event.v1).

    The id is derived deterministically from the record's identity (event
    type, task, attempt, source, occurrence time), so re-reading the same
    trace yields the same id. That makes reconstruction idempotent (issue
    #154): a reconstruct re-append of an event already in the durable log is
    skipped by the stable primary key rather than created twice.
    """
    payload = record.get("payload")
    occurred = record.get("occurred_at")
    occurred_at = _parse_ts(occurred) if occurred else datetime.now(UTC)
    identity = (
        f"{record.get('event_type')}|{task_id}|{attempt_id}|{record.get('source')}|{occurred_at.isoformat()}"
    )
    stable = hashlib.sha1(identity.encode(), usedforsecurity=False).hexdigest()[:12]
    return Event(
        id=f"ev-{stable}",
        event_type=str(record.get("event_type") or "task.progress"),
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        attempt_id=attempt_id,
        source=str(record.get("source") or "acp"),
        occurred_at=occurred_at,
        # The trace replays what happened; "recorded" is the event's own time,
        # not when this file was read, so staleness reflects real activity.
        recorded_at=occurred_at,
        payload=payload if isinstance(payload, dict) else {},
    )


def _parse_ts(value: object) -> datetime:
    """A datetime from an ISO string the trace wrote (UTC)."""
    return datetime.fromisoformat(str(value))


def _gh() -> str:
    """The gh executable's absolute path (S607: no partial path)."""
    found = shutil.which("gh")
    if not found:
        message = "gh is not installed"
        raise DeliveryError(message)
    return found


def _fetch_open_issues(repo: str) -> list[BoardIssue]:
    """Open issues as the selector sees them, from the authenticated board.

    A PR for the same branch counts as already in flight, so the loop does
    not start a second delivery for it.
    """
    gh = _gh()
    probe = subprocess.run(  # noqa: S603 - gh with our own arguments
        # --limit 500: gh defaults to the 30 newest open issues, so with more
        # than 30 open issues the oldest (the highest-priority, created first)
        # are invisible to the loop (HANDOVER §0.3, issue #254).
        [
            gh,
            "issue",
            "list",
            "-R",
            repo,
            "--state",
            "open",
            "--limit",
            "500",
            "--json",
            "number,title,labels",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if probe.returncode != 0:
        message = f"dev-org work: cannot read the board: {probe.stderr.strip()[-200:]}"
        raise DeliveryError(message)
    issues = json.loads(probe.stdout)
    result: list[BoardIssue] = []
    for issue in issues:
        number = str(issue["number"])
        prs = subprocess.run(  # noqa: S603 - gh with our own arguments
            [gh, "pr", "list", "-R", repo, "--state", "open", "--head", f"devorg-t-GH-{number}-fix"],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        labels = frozenset(str(label["name"]) for label in (issue.get("labels") or []))
        result.append(
            BoardIssue(
                external_id=number,
                title=str(issue["title"]),
                labels=labels,
                has_open_pr=bool(prs.stdout.strip()),
            )
        )
    return result


def _apply_tmux_view(
    *, rows: list[dict[str, object]] | None = None, start: dict[str, object] | None = None
) -> list[str]:
    """Create, update, and repair devorg- sessions from the current work view.

    One reconciler drives both the explicit ``tmux --apply`` and the automatic
    attach at delivery start: it reads the work view of the trace, records a
    delivery's start as a seeded session when one is supplied, and reconciles
    every active row into a ``devorg-<task>`` session (issue #183). Best-effort
    and silent on no work: a failure to reconcile (no trace, no tmux, no rows)
    never stops a delivery. Returns the session names that were reconciled.
    """
    sessions: list[str] = []
    try:
        names, diagnostics = _reconcile_tmux(rows or [], start=start)
    except OSError:
        return sessions
    for diagnostic in diagnostics:
        print(f"dev-org tmux: {diagnostic}", file=sys.stderr)  # noqa: T201
    return names


def _reconcile_tmux(
    rows: list[dict[str, object]], *, start: dict[str, object] | None = None
) -> tuple[list[str], list[str]]:
    """Reconcile the work-view rows into devorg- sessions; return (names, diag).

    When ``start`` (the starting delivery's context) is given, its task is
    guaranteed a row even on a cold start with an empty trace, so a fresh
    tmux socket still gets its ``devorg-<task>`` session. Rows without an
    explicit model are enriched from the recorded session starts. The one
    service instance is used here and nowhere you can see the work — a single
    reconciler, driven by the recorded session start, not pre-existing trace
    rows alone.
    """
    rows = _rows_with_start(rows, start)
    rows = _enrich_rows_with_models(rows)
    view = _tmux_view_command
    history = "while true; do clear; dev-org session --task {task_id} 2>/dev/null; sleep 5; done"
    service = TmuxSessions(view_command=view, history_command=history)
    names, diagnostics = service.apply(rows)
    # Sessions whose deliveries ended must not linger and look "in flight"
    # (issue #216): remove every devorg- session that is not an active row.
    # Only do this when we actually know the active set: with no rows at all
    # (an empty trace — e.g. an operator cleared it, or check reset it) the
    # list is "unknown", not "empty", and killing everything would drop an
    # active delivery's session (observed live on #217). So the guard is
    # `rows` truthy, not the reconciled names.
    if rows:
        stale = service.remove_stale(names)
        for name in stale:
            diagnostics.append(f"{name}: delivery ended; session removed")
    return names, diagnostics


def _rows_with_start(
    rows: list[dict[str, object]], start: dict[str, object] | None
) -> list[dict[str, object]]:
    """Guarantee the starting delivery has a row, synthesising one if needed.

    On a cold start the trace has no work-view rows yet, but a delivery is
    genuinely starting. ``start`` carries its own identity and engine/model so
    the pane has content to seed even before the trace records a progress
    event; this is the recorded session start that drives reconciliation.
    """
    if start is None:
        return rows
    task_id = str(start["task_id"])
    for row in rows:
        if row["task_id"] == task_id:
            merged = dict(row)
            merged.setdefault("model", start.get("model") or "unknown")
            merged.setdefault("attempt_id", start.get("attempt_id") or f"a-{task_id}")
            return [merged, *[r for r in rows if r["task_id"] != task_id]]
    seeded = {
        "task_id": task_id,
        "external_id": str(start.get("external_id") or ""),
        "title": str(start.get("title") or task_id),
        "priority": "P2",
        "status": str(start.get("status") or "running"),
        "engine": str(start.get("engine") or "acp"),
        "model": str(start.get("model") or "unknown"),
        "attempt_id": str(start.get("attempt_id") or f"a-{task_id}"),
        "last_verified_progress": "starting session",
        "stale": False,
    }
    return [seeded, *rows]


def _session_start_models() -> dict[str, object]:
    """The engine model each recorded delivery start carried, by task id."""
    trace = CONFIG_DIR / "follow.jsonl"
    models: dict[str, object] = {}
    try:
        lines = trace.read_text(encoding="utf-8").splitlines()
    except OSError:
        return models
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict) or record.get("event_type") != "session.started":
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict) or not payload.get("model"):
            continue
        task_id = str(record.get("task_id") or "")
        if task_id:
            models[task_id] = payload["model"]
    return models


def _enrich_rows_with_models(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    """Add the engine model to each row from its recorded session start.

    The model is not part of a work-view row; it lives in the record made when
    the delivery started (issue #183). Reading those records back gives an
    explicit ``tmux --apply`` the same model the automatic attach had, so a
    reattach later shows the same pane content.
    """
    if not rows:
        return rows
    models = _session_start_models()
    if not models:
        return rows
    enriched: list[dict[str, object]] = []
    for row in rows:
        updated = dict(row)
        task_id = str(row["task_id"])
        if not updated.get("model") and task_id in models:
            updated["model"] = models[task_id]
        enriched.append(updated)
    return enriched


def _tmux_view_command(row: dict[str, object]) -> str:
    """The pane command for one row: seed the delivery, then live-follow.

    The first lines name the issue, attempt, engine/model, latest observed
    action, and latest independently verified result, so even a cold-started
    pane shows why it exists; the banner is part of the follow loop, so it is
    re-drawn with every refresh instead of being cleared away.
    """
    task_id = str(row["task_id"])
    issue = str(row.get("external_id") or task_id)
    attempt = str(row.get("attempt_id") or f"a-{task_id}")
    engine = str(row.get("engine") or "acp")
    # Never a silent "default": a delivery whose model is not recorded is shown
    # honestly as unknown (t-GH-233), so a reattach after the trace is cleared
    # cannot masquerade a missing value as the engine's real choice.
    model = str(row.get("model") or "unknown")
    action = str(row.get("last_verified_progress") or "starting session")
    verified = str(row.get("last_verified_progress") or str(row.get("verified_result") or "none yet"))
    lines = [
        f"DEV-ORG {task_id}",
        f"issue:    {issue}",
        f"attempt:  {attempt}",
        f"engine:   {engine}",
        f"model:    {model}",
        f"action:   {action}",
        f"verified: {verified}",
    ]
    banner = " ".join(f"echo {shlex.quote(line)};" for line in lines)
    # The pane is its own follow reader (--cursor devorg-<task>), so it keeps
    # a stable cursor and never consumes the operator's stream (#302); --watch
    # 5 gives the pane its live refresh without an external watch.
    loop = (
        f"while true; do clear; {banner} echo; "
        f"dev-org follow --watch 5 --cursor devorg-{task_id} 2>/dev/null; sleep 1; done"
    )
    return f"sh -c {shlex.quote(loop)}"


def _record_session_start(start: dict[str, object]) -> None:
    """Record a delivery start in the trace so reconciliation can see it.

    The delivery's own context (issue, attempt, engine, model) is written as a
    ``session.started`` event line before the engine begins. It is the
    recorded session start that drives both the automatic attach and a later
    explicit ``tmux --apply``: even with an otherwise-empty trace, the task
    has a row and a pane can be seeded. Best-effort: a write failure never
    stops the delivery.
    """
    trace = CONFIG_DIR / "follow.jsonl"
    node_id = str(start.get("node") or "")
    record = {
        "event_type": "session.started",
        "task_id": str(start["task_id"]),
        "title": str(start.get("title") or start["task_id"]),
        "organization_id": "o-1",
        "project_id": "p-1",
        "source": str(start.get("engine") or "acp"),
        # The attempt's own run identity at the top of the record too, so the
        # trace loaders and reconstruction can attribute this start to its
        # run rather than the whole task (issue #193).
        "attempt_id": str(start.get("attempt_id") or "a-" + str(start["task_id"])),
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {
            "session_started": True,
            "agent_reported": True,
            "model": str(start.get("model") or "default"),
            "attempt_id": str(start.get("attempt_id") or "a-" + str(start["task_id"])),
            **({"node": node_id} if node_id else {}),
        },
    }
    try:
        trace.parent.mkdir(parents=True, exist_ok=True)
        with trace.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
    except OSError:
        pass


def _durable_event_sink() -> Callable[[dict[str, object]], None] | None:
    """A sink that appends each observed event to the durable log (#90).

    Best-effort and silent: if PostgreSQL is unreachable, events go only to
    the JSONL trace and the delivery continues. The sink returns None (no
    durable write) when the database cannot be reached, so the caller never
    depends on it.

    Direct durable-store reach is hub-only (issue #211): without believable hub
    credentials no durable sink is built — event payloads fall back to the
    trace alone.
    """
    if not hub_credentialed():
        return None
    try:
        dsn = os.environ.get("DEVORG_PG_DSN", DEFAULT_HUB_DSN)
        conn = psycopg.connect(dsn)
    except Exception:  # noqa: BLE001 - no durable log reachable
        return None
    store = PostgresStore(conn)

    def sink(record: dict[str, object]) -> None:
        try:
            task_id = str(record.get("task_id") or "")
            if task_id and store.get_task(task_id) is None:
                store.save_task(
                    Task(
                        id=task_id,
                        organization_id=str(record.get("organization_id") or ""),
                        project_id=str(record.get("project_id") or ""),
                        title=str(record.get("title") or task_id),
                    )
                )
            # Attribute the event to the run identity the record names (issue
            # #193), so the durable log keeps each attempt's history separate
            # from the task's other attempts; an event with no attempt stays
            # task-scoped.
            attempt_id = str(record.get("attempt_id") or "")
            if task_id and attempt_id and store.get_attempt(attempt_id) is None:
                store.save_attempt(Attempt(id=attempt_id, task_id=task_id, status="running"))
            store.append_event(_event_from_trace(record, task_id=task_id, attempt_id=attempt_id))
        except Exception:  # noqa: BLE001 - a durable-log write never fails the delivery
            return

    return sink


def _verb(args: argparse.Namespace) -> str:
    """The dispatch verb (deliver or work) for a diagnostic message."""
    return getattr(args, "command", "deliver") or "deliver"


def _engine_model() -> str | None:
    """The engine model for delivery sessions, from the OpenCode config.

    Reads ``model`` from the OpenCode configuration OpenCode itself uses
    (the operator's own windows point at ``engy/deepseek-v4-flash-0731``);
    without it, a delivery session falls back to the free default and hits
    the "Free usage limit reached" bug (issue #151). None means the caller
    leaves the engine's own default in place.
    """
    scratch = pathlib.Path("/tmp/opencode/opencode.jsonc")  # noqa: S108 - the harness-approved delivery config
    for candidate in (scratch, pathlib.Path.home() / ".config/opencode/opencode.jsonc"):
        try:
            text = candidate.read_text(encoding="utf-8")
            # Strip //-comments (the config is JSONC, not JSON).
            clean = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//"))
            config = json.loads(clean)
            model = config.get("model")
            if isinstance(model, str) and model:
                return model
        except OSError, ValueError:
            continue
    return None


def _delivery_lease(*, external_id: str, run_token: str) -> tuple[str, dict[str, object]]:
    """The delivery's durable lease: its stable claim key and claim.

    One stable claim per issue, acquired once at the delivery entry so a
    concurrent worker or a restart cannot start a second delivery for the same
    issue (issue #168). ``run_token`` is this run's fencing value; ownership
    of every external action is decided by the same durable lease. The claim
    is an operation in the journal, the same surface as ``start``/``open_pr``.

    ``claimed_at`` is the moment this run took the lease. A delivery killed
    mid-run (a connection drop, a crash) never releases its claim, so the
    store's ``try_claim_operation`` treats a claim older than the lease TTL
    as stale: a later, genuinely new run may take it over (issue #253). The
    timestamp is written here with the claim so the expiry is decided by the
    same durable record, never by an in-memory guess.
    """
    task_id = f"t-{external_id}"
    claim_key = f"start-{task_id}"
    claim: dict[str, object] = {
        "operation_key": claim_key,
        "actor": "worker-1",
        "operation": "start",
        "payload": {"task_id": task_id, "branch": delivery_branch(task_id)},
        "status": "pending",
        "external_ref": None,
        "token": run_token,
        "claimed_at": datetime.now(UTC).isoformat(),
    }
    return claim_key, claim


def _durable_operation_journal() -> OperationJournal | PostgresOperationJournal:
    """The durable operations journal for deliveries, or the in-memory twin.

    Ownership and idempotency at the delivery entry are decided by a durable
    lease in the operations journal (issue #168). When PostgreSQL is
    unreachable the in-memory journal stands in — the delivery still runs, but
    its lease does not survive the process (honest: presented as the temporary
    fallback, never as a durable one). Direct store reach is hub-only (issue
    #211): without believable hub credentials the journal is the in-memory twin
    — a node/session-running delivery never opens the operator's database.
    """
    if not hub_credentialed():
        return OperationJournal()
    try:
        dsn = os.environ.get("DEVORG_PG_DSN", DEFAULT_HUB_DSN)
        conn = psycopg.connect(dsn)
        return PostgresOperationJournal(store=PostgresStore(conn))
    except Exception:  # noqa: BLE001 - no durable lease reachable; fall back
        return OperationJournal()


def _remote_engine(*, delegate: EngineAdapter, node_id: str) -> EngineAdapter | None:
    """Wrap an engine adapter so its session runs on a remote node (issue #201).

    Returns a ``RemoteEngine`` bound to the given delegate engine and node, or
    None when the node cannot be dispatched (no usable ssh transport), so the
    delivery entry can report a concrete blockage instead of silently running
    locally. Choosing whether to run remote is the caller's job; the core
    runner still only knows the EngineAdapter contract.
    """
    try:
        return RemoteEngine(delegate=delegate, transport=SSHRemoteTransport(), node_id=node_id)
    except Exception:  # noqa: BLE001 - an unavailable transport is a blockage, not a silent fallback
        return None


def _run_delivery(args: argparse.Namespace, *, external_id: str) -> int:  # noqa: C901, PLR0911 - the mandate gate adds a legit refusal branch
    """Shared delivery setup and run; the exit code."""
    # The delivery/merge/publish surface is the operator's hub mandate (issue
    # #211): a session or node context that attempts it is refused before any
    # writing starts, with the mandate reason naming the command and profile.
    if _gate_privileged("deliver"):
        return 1
    #: The shared main working copy from which per-delivery worktrees are
    #: created. /tmp/opencode is the harness-approved scratch area for this
    #: machine; dev-org delivers itself from this checkout.
    workspace = pathlib.Path(args.workspace or "/tmp/opencode/dev-org-delivery")  # noqa: S108
    #: Each delivery runs in its own git worktree under a durable root outside
    #: /tmp and outside the shared checkout (ADR-DEV-020), so two deliveries
    #: never share a working tree and a delivery survives a reboot.
    worktrees_root = default_worktrees_root()
    # The chosen task x node x model are validated before any lease is acquired
    # or engine session starts: an unknown node or malformed model is a concrete
    # refusal, never a silent fallback to the default (issue #208).
    node_id = getattr(args, "node", None)
    explicit_model = getattr(args, "model", None)
    try:
        _validate_dispatch(node_id or "local", explicit_model)
    except DeliveryError as error:
        print(f"dev-org {_verb(args)}: {error}")  # noqa: T201
        return 1
    app_id = _read_key("GITHUB_APP_ID")
    if not app_id or not PEM_FILE.exists():
        if not app_id:
            print("dev-org deliver: GITHUB_APP_ID is missing from ~/.config/dev-org/keys.env")  # noqa: T201
        if not PEM_FILE.exists():
            print("dev-org deliver: dev-org-app.pem is missing from ~/.config/dev-org")  # noqa: T201
        return 1

    adapter = GitHubAdapter(app_id=int(app_id), private_key_path=PEM_FILE, repo=args.repo)
    # The delivery's durable lease: one stable claim per issue, acquired at
    # the entry so a concurrent worker or a restart cannot start a second
    # delivery for the same issue (issue #168). The claim is keyed by the
    # issue's task id; the token is this run's fencing value. Ownership of
    # every external action is then decided by this same durable lease (not
    # ``ownership=lambda: True``): the gateway refuses an action once the
    # current claim is held by another run.
    journal = _durable_operation_journal()
    run_token = uuid.uuid4().hex[:12]
    claim_key, claim = _delivery_lease(external_id=external_id, run_token=run_token)
    if not journal.claim(claim):
        print(  # noqa: T201
            f"dev-org deliver: {external_id} is already started by another worker "
            "or by an in-flight delivery; not starting a second one."
        )
        return 1
    gateway = GatewayService(
        board=adapter,
        git=adapter,
        policy=make_policy(),
        journal=journal,
        # Ownership is the durable lease: this run owns external actions only
        # while it still holds the claim it just acquired.
        ownership=lambda: journal.holds(claim_key, run_token),
    )
    # Choosing the engine is the caller's job (adapter selection), never the
    # core's: the runner only knows the EngineAdapter contract. The ACP engine
    # writes an append-only progress trace that `dev-org follow` reads while
    # the delivery runs; it is an observability sink, not the store (#90). The
    # engine also appends each event to the durable log when it is reachable.
    trace = CONFIG_DIR / "follow.jsonl"
    # The model is the caller's explicit --model if given, else the OpenCode
    # config's model, else the engine default: a chosen model is used and is
    # recorded with the delivery, never only the config default (issue #208).
    chosen_model = explicit_model or _engine_model()
    engine: EngineAdapter = OpenCodeApcAdapter(
        trace_path=trace, event_sink=_durable_event_sink(), model=chosen_model
    )
    # Named remote-node dispatch (issue #201, ADR-DEV-018): when the caller
    # names a remote node on the delivery verbs, the engine session is routed
    # to that node through a RemoteEngine adapter; ``local`` (the default)
    # leaves the session on this machine. The durable lease above is untouched
    # — it is keyed by the issue, not by a node — so a remote run holds the
    # exact same single-owner guarantee and is pushed and verified identically.
    # A node that cannot be dispatched (no ssh) makes this a concrete blockage,
    # never a silent local run.
    if node_id and node_id != "local":
        dispatched = _remote_engine(delegate=engine, node_id=node_id)
        if dispatched is None:
            print(  # noqa: T201
                f"dev-org {_verb(args)}: node {node_id} is not available for a remote dispatch; "
                "no ssh transport or no delegated engine; not running locally instead."
            )
            journal.release(claim_key)
            return 1
        engine = dispatched
    # The host project's own documented gates, run on the delivery branch so
    # the PR body's "how verified" is measured, not claimed. dev-org checks
    # itself with its own check command; the runner runs whatever the caller
    # supplies, so a different project would supply its own gates.
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=engine,
        verify_commands=("uv run dev-org check",),
        worktrees_root=worktrees_root,
    )
    # Surface the delivery as a devorg- tmux session before it starts. The
    # starting delivery's own context (issue, attempt, engine, model) is
    # recorded first, so reconciliation is driven by that recorded session
    # start and a cold start (empty trace, fresh socket) still gets its
    # session. Best-effort; never blocks the delivery.
    task_id = f"t-{external_id}"
    engine_name = getattr(engine, "engine_name", "acp")
    # This run's own stable identity (issue #193): the same run token that
    # fences the delivery lease becomes the attempt's id, so the recorded
    # session start below, the events the engine journals, and the work view
    # all attribute this attempt to the same run — distinct from any earlier
    # attempt of the same issue after a retry or a restart.
    attempt_id = f"a-{task_id}-{run_token}"
    start = {
        "task_id": task_id,
        "external_id": external_id,
        "title": external_id,
        "engine": engine_name,
        "model": chosen_model or "default",
        "attempt_id": attempt_id,
        "node": node_id or "local",
    }
    _record_session_start(start)
    _apply_tmux_view(start=start)
    try:
        result = runner.deliver(external_id=external_id, attempt_id=attempt_id)
    except DeliveryError as error:
        # The delivery failed; release this run's own claim so the issue stays
        # retryable on the board (a genuine retry, not a concurrent duplicate).
        journal.release(claim_key)
        print(f"dev-org deliver: {error}")  # noqa: T201
        return 1
    except Exception as error:  # noqa: BLE001 - any failure must give the lease back
        # A failure that is not a DeliveryError (e.g. a gateway RuntimeError
        # on open_pr) must still release the durable lease, or the issue is
        # stuck on the board — a retry is refused as "already started by
        # another worker" (issue #190). Release, surface, and fail.
        journal.release(claim_key)
        print(f"dev-org deliver: {error}")  # noqa: T201
        return 1
    print(f"dev-org deliver: {result['external_id']} -> PR #{result['pr']} on {result['branch']}")  # noqa: T201
    return 0


def _merge_state_store(args: argparse.Namespace) -> MergeStateStore:
    """The merge state store for this invocation (overridable for tests)."""
    return MergeStateStore(getattr(args, "state", None))


def _merge_adapter(repo: str) -> GitHubAdapter | None:
    """A GitHub adapter for the merge surface, or None without app credentials."""
    app_id = _read_key("GITHUB_APP_ID")
    if not app_id or not PEM_FILE.exists():
        return None
    return GitHubAdapter(app_id=int(app_id), private_key_path=PEM_FILE, repo=repo)


def _merge_gateway(adapter: GitHubAdapter) -> GatewayService:
    """Wire the merge adapter under the separate promotion policy."""
    return GatewayService(
        board=adapter,
        git=adapter,
        merge=adapter,
        policy=make_merge_policy(),
        ownership=lambda: True,
    )


def _merge_event_sink() -> Callable[[str, dict[str, object]], None]:
    """Append merge decisions to the same trace ``dev-org follow`` reads."""
    trace = CONFIG_DIR / "follow.jsonl"

    def sink(event_type: str, payload: dict[str, object]) -> None:
        try:
            trace.parent.mkdir(parents=True, exist_ok=True)
            with trace.open("a", encoding="utf-8") as handle:
                handle.write(
                    json.dumps(
                        {
                            "event_type": event_type,
                            "task_id": "",
                            "source": "dev-org-merge",
                            "occurred_at": datetime.now(UTC).isoformat(),
                            "payload": payload,
                        }
                    )
                    + "\n"
                )
        except OSError:
            return

    return sink


def _decided_risk(paths: list[str], labels: list[str], body: str) -> str:
    """The change's risk class, using the risk classifier when it is present.

    t-GH-262 owns the classifier; this caller uses it when the module exists
    and otherwise falls back to the conservative label rules. A declaration in
    the PR body may raise the class but never lower it.
    """
    decided: str = risk_from_labels(labels)
    try:
        module = importlib.import_module("dev_org.core.risk")
        classifier = module.RiskClassifier()
        decided = str(classifier.classify(paths=list(paths), labels=list(labels)))
    except (ImportError, AttributeError, TypeError):
        pass
    declared = risk_from_declaration(body)
    return higher_risk(decided, declared or "low")


def _merge_snapshots(adapter: GitHubAdapter) -> list[dict[str, object]]:
    """Read the open PRs and enrich them with risk and review gate facts."""
    try:
        protection = adapter.branch_protection()
    except Exception:  # noqa: BLE001 - an unreadable protection fails closed
        protection = {"required_checks": False, "strict": False}
    snapshots: list[dict[str, object]] = []
    for raw in adapter.list_open_prs():
        number = str(raw.get("number") or "")
        try:
            reviews = adapter.pr_reviews(pr=number)
        except Exception:  # noqa: BLE001 - no review evidence means no review
            reviews = []
        try:
            paths = adapter.pr_files(pr=number)
        except Exception:  # noqa: BLE001 - an unreadable diff cannot raise the class
            paths = []
        labels_raw = raw.get("labels")
        labels = [str(label) for label in labels_raw] if isinstance(labels_raw, list) else []
        review_present, approvals, blocking = review_summary(reviews)
        snapshots.append(
            {
                **raw,
                "risk": _decided_risk(paths, labels, str(raw.get("body") or "")),
                "review_present": review_present,
                "approvals": approvals,
                "blocking_findings": blocking,
                "required_checks": bool(protection.get("required_checks")),
                "strict_up_to_date": bool(protection.get("strict")),
            }
        )
    return snapshots


def _merge_status_line(state: object) -> str:
    """One deterministic status line for the merge service."""
    enabled = bool(getattr(state, "enabled", True))
    rounds = int(getattr(state, "rounds_completed", 0))
    total = int(getattr(state, "shadow_rounds", 0))
    armed = getattr(state, "armed_pr", None)
    return (
        f"dev-org merge: automatic merging is {'on' if enabled else 'off'}; "
        f"shadow rounds {rounds}/{total}; armed PR: {('#' + str(armed)) if armed else 'none'}."
    )


def _merge_pass(args: argparse.Namespace, *, quiet: bool = False) -> int:
    """Run one merge pass against the live repository."""
    repo = str(getattr(args, "repo", "roykollensvendsen/dev-org"))
    adapter = _merge_adapter(repo)
    if adapter is None:
        if not quiet:
            print("dev-org merge: GitHub App id/key missing; cannot read pull requests.")  # noqa: T201
        return 1
    store = _merge_state_store(args)
    service = MergeService(
        gateway=_merge_gateway(adapter),
        store=store,
        on_event=_merge_event_sink(),
    )
    try:
        snapshots = _merge_snapshots(adapter)
    except Exception as error:  # noqa: BLE001 - a read failure must not arm anything
        print(f"dev-org merge: could not read pull requests: {error}")  # noqa: T201
        return 1
    decision: MergeDecision = service.run_once(snapshots)
    if not quiet:
        print(f"dev-org merge: {decision.reason}")  # noqa: T201
    return 0


def merge(args: argparse.Namespace) -> int:
    """Arm gated auto-merge for one PR at a time, or switch the service off.

    The default is one merge pass: it reads the open PRs, applies the gates,
    and arms at most one PR through ``gh pr merge --auto --rebase``. Shadow
    mode logs ``would merge`` for the configured rounds before any live arm.
    ``--off`` is the one command that stops automatic merging (and disarms
    live auto-merges when GitHub is reachable); ``--on`` resumes it.
    ``--shadow N`` starts a fresh N-round shadow period, and ``--status``
    prints the durable state.
    """
    if _gate_privileged("merge"):
        return 1
    store = _merge_state_store(args)
    repo = str(getattr(args, "repo", "roykollensvendsen/dev-org"))

    if getattr(args, "off", False):
        state = store.load()
        state.enabled = False
        state.armed_pr = None
        store.save(state)
        disarmed: list[str] = []
        adapter = _merge_adapter(repo)
        if adapter is not None:
            service = MergeService(gateway=_merge_gateway(adapter), store=store)
            try:
                disarmed = service.disable()
            except Exception as error:  # noqa: BLE001 - the off switch still worked
                print(f"dev-org merge: could not disarm live PRs: {error}")  # noqa: T201
        print("dev-org merge: automatic merging is off.")  # noqa: T201
        if disarmed:
            print(f"dev-org merge: disarmed PR(s): {', '.join('#' + pr for pr in disarmed)}")  # noqa: T201
        return 0

    if getattr(args, "on", False):
        state = store.load()
        state.enabled = True
        store.save(state)
        print(_merge_status_line(state))  # noqa: T201
        return 0

    shadow = getattr(args, "shadow", None)
    if shadow is not None:
        state = store.load()
        state.shadow_rounds = max(0, int(shadow))
        state.rounds_completed = 0
        store.save(state)
        print(_merge_status_line(state))  # noqa: T201
        return 0

    if getattr(args, "status", False):
        print(_merge_status_line(store.load()))  # noqa: T201
        return 0

    return _merge_pass(args)


#: command name -> the handler that runs it; shared by dispatch and by the
#: per-command help descriptions build_parser attaches.
_HANDLER: dict[str, Callable[[argparse.Namespace], int]] = {
    "check": check,
    "compare": compare,
    "completion": completion,
    "cooperate": cooperate,
    "deliver": deliver,
    "follow": follow,
    "init": init,
    "inbox": inbox,
    "interrupt": interrupt,
    "knowledge": knowledge,
    "message": message,
    "model": model,
    "merge": merge,
    "node": node,
    "reconstruct": reconstruct,
    "roles": roles_cmd,
    "session": session,
    "sessions": sessions_cmd,
    "send": send,
    "steer": steer,
    "thread": thread,
    "tmux": tmux,
    "work": work,
    "workload": workload,
}


def build_parser() -> argparse.ArgumentParser:
    """The dev-org argument parser: one subparser per command (t-GH-202).

    Every command is its own submapping with only its own options, so
    ``dev-org --help`` lists the commands and ``dev-org <command> --help``
    shows that command's options alone — the surface a newcomer explores. The
    epilog turns that surface into the everyday workflows by naming, for each
    workflow stage, the command that reaches it.
    """
    parser = argparse.ArgumentParser(
        prog="dev-org",
        description=__doc__,
        epilog=_workflow_epilog(),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="command", title="commands", metavar="<command>")
    for name in COMMANDS:
        subparser = subparsers.add_parser(
            name,
            help=COMMAND_HELP[name],
            description=(_HANDLER[name].__doc__ or COMMAND_HELP[name]),
        )
        if name == "completion":
            subparser.add_argument(
                "shell",
                nargs="?",
                choices=("bash", "zsh"),
                default="bash",
                help="the shell to print a completion script for (default bash)",
            )
        if name == "knowledge":
            subparser.add_argument(
                "action",
                nargs="?",
                choices=("share", "query"),
                default="query",
                help="share a record or query the memory (default query)",
            )
        for option in COMMAND_OPTIONS[name]:
            _add_option(subparser, option)
    return parser


def _add_option(parser: argparse.ArgumentParser, option: Option) -> None:
    """Add one table option to a parser, translating its kind to argparse."""
    kwargs: dict[str, Any] = {"help": option.help}
    if option.action == "store_true":
        kwargs["action"] = "store_true"
    else:
        kwargs["default"] = option.default
        if option.kind == "float":
            kwargs["type"] = float
        elif option.kind == "int":
            kwargs["type"] = int
    if option.dest:
        kwargs["dest"] = option.dest
    parser.add_argument(*option.flags, **kwargs)


def _workflow_epilog() -> str:
    """The help epilog: how a newcomer reaches each everyday workflow stage."""
    return (
        "Common workflows:\n"
        "  pick    dev-org work --dry-run        (dry run: the shape of the choice)\n"
        "  pick    dev-org work                  (choose the next clear issue and deliver it)\n"
        "  watch   dev-org follow                (live event stream)\n"
        "  watch   dev-org tmux                  (work view as a tmux group)\n"
        '  steer   dev-org steer --task t-GH-77 --text "..."   (into a live delivery)\n'
        "  review  dev-org session --task t-GH-77  (read a delivery's transcript)\n"
        "  review  dev-org follow --task t-GH-77  (that delivery's distinct steps)\n"
        "  merge   dev-org merge --status          (gated auto-merge; --off stops it)\n"
        "Completion:\n"
        '  bash   eval "$(dev-org completion bash)"   (add to ~/.bashrc)\n'
        "  zsh    source <(dev-org completion zsh)    (add to ~/.zshrc)"
    )


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and dispatch. Returns a process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "deliver" and not args.issue:
        parser.error("deliver needs --issue <number>")
    handler = _HANDLER.get(args.command)
    if handler is not None:
        return handler(args)
    sys.stdout.write("dev-org: nothing to do yet; try 'dev-org check', 'dev-org work', or 'dev-org init'\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
