"""Application use cases shared by the command, REST, and MCP entries.

The entry use cases shared by the REST and MCP inbound entries (A77) live in
:class:`EntryService`. The command-line use cases live below it: the command
modules under :mod:`dev_org.commands` are thin argument/printing adapters over
these functions, so the same delivery, observation, and communication logic is
available to any entry without importing the CLI (issue t-GH-267).

This is a top-level composition root (same position as the CLI and the MCP
server, ADR-DEV-013): it wires core use cases, policy, and state together, and
nothing under a layer imports it back, so the module graph stays acyclic.
"""

from __future__ import annotations

import functools
import os
import shutil
import subprocess
import sys
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, NoReturn, Protocol

import psycopg

from dev_org import cli_errors, gh_auth, settings
from dev_org.agents import engine_settings
from dev_org.agents import registry as engine_registry
from dev_org.agents.session_history import (
    Entry,
    SessionHistory,
    claude_code_folder,
    claude_code_projects_path,
    transcript_entries,
    transcript_supported,
)
from dev_org.agents.session_steer import SessionSteer, SteerError
from dev_org.agents.session_store import opencode_session_store
from dev_org.attempts import run as _run
from dev_org.attempts.finish import advance_checking, finish_attempt
from dev_org.attempts.records import issue_records, load_attempts
from dev_org.attempts.steps import SeamedLook, Seams, start_once_seamed
from dev_org.core.board import (
    BoardIssue,
    eligible,
    pick,
    slice_reasons,
)
from dev_org.core.board_loop import BoardLoop, CheckoutStaleError, CheckoutStatus
from dev_org.core.board_states import BoardKeeper, IssueFacts
from dev_org.core.board_states import stamp as board_stamp
from dev_org.core.branches import branch_for_pick
from dev_org.core.comm import SessionComms, UnknownRoleError
from dev_org.core.delivery import (
    DeliveryError,
    DeliveryRefusedError,
    DeliveryRunner,
    clean_scratch,
    default_workspace,
    default_worktrees_root,
    delivery_identity,
    ensure_delivery_workspace,
    make_policy,
    scratch_pause_reason,
)
from dev_org.core.delivery.checks import last_check_time_from
from dev_org.core.delivery.git_auth import PUSH_FAILED
from dev_org.core.delivery.workspace import attempt_tmp_path, sweep_attempt_tmp, with_attempt_tmp
from dev_org.core.log import (
    DeliveryWork,
    measure_delivery_work,
)
from dev_org.core.message_channel import MessageChannel, MessageEvents, MessageSink
from dev_org.core.queue_insight import DelayRecords, QueueInsight
from dev_org.core.session_registry import SessionRegistry
from dev_org.core.tmux import DEVORG_TMUX_SERVER, TmuxSessions
from dev_org.core.work_view import WorkView
from dev_org.follow import watch as _follow_watch
from dev_org.follow.trace import RawTraceTail, load_trace, read_trace_records
from dev_org.follow.watch import durable_events
from dev_org.gateway import dependency_reads as _dependency_reads
from dev_org.gateway.board_dir import BoardDirAdapter, BoardDirError
from dev_org.gateway.board_read import expert_reads as _expert_reads
from dev_org.gateway.board_read import reads as _board_reads
from dev_org.gateway.clock import Clock
from dev_org.gateway.engine_script import ScriptedEngine, ScriptError
from dev_org.gateway.github import GitHubAdapter
from dev_org.gateway.github_dir import GitHubDirAdapter, GitHubDirError
from dev_org.gateway.local import LocalBoardAdapter
from dev_org.gateway.service import GatewayService, OperationJournal
from dev_org.identity import PrincipalContext
from dev_org.knowledge.memory import KnowledgeProposal, ScopeRefusedError
from dev_org.loop_control import start_loop, stop_loop
from dev_org.loop_control.start import AttemptParts
from dev_org.loop_wiring import merge_pass as _merge_pass
from dev_org.loop_wiring.tmux import apply_tmux_view, record_session_start
from dev_org.profile import (
    ProfileError,
    allowed,
    hub_credentialed,
    mandate_reason,
    require_hub_dsn,
    resolve_profile,
)
from dev_org.settings import engine_model as _engine_model
from dev_org.settings import load_limits as _load_limits
from dev_org.settings import resolve_engine_key as _resolve_engine_key
from dev_org.settings import scratch_dir as _scratch_dir
from dev_org.sinks import loop_journal as _loop_journal
from dev_org.sinks.records import log_store
from dev_org.state import PostgresOperationJournal
from dev_org.state import trace_file as _trace_file
from dev_org.state.models import Event
from dev_org.state.pg_store import PostgresStore
from dev_org.state.store import InMemoryStore

# The follow view reads the hub's events read-only; the joining part picks the store.
_follow_watch.EVENT_LOG = functools.partial(PostgresStore, read_only=True)

if TYPE_CHECKING:
    import argparse
    import pathlib
    from collections.abc import Callable
    from collections.abc import Set as AbstractSet

    from dev_org.identity import PrincipalContext
    from dev_org.policy.engine import PolicyEngine


#: The loop's board reads, under the names they had here before they moved to
#: the board-read module (issue #1867); commands and tests still reach them so.
#: The service hands each read the app-token ``gh`` runner the gateway may not import.
_gh = _board_reads.gh
_ensure_loop_labels = functools.partial(_board_reads.ensure_loop_labels, run=gh_auth.run_gh)
_fetch_open_issues = functools.partial(_board_reads.fetch_open_issues, run=gh_auth.run_gh)
_open_prs = functools.partial(_board_reads.open_prs, run=gh_auth.run_gh)
_closed_dependency_states = functools.partial(_board_reads.closed_dependency_states, run=gh_auth.run_gh)
_fetch_local_issues = _board_reads.fetch_local_issues
_local_board = _board_reads.local_board
_branch_issue_number = _board_reads.branch_issue_number

#: The local check a delivery runs before it opens its pull request. It
#: installs every optional extra, as continuous integration does, because this
#: module imports the database driver, which is an extra: without it dev-org
#: cannot start in a fresh delivery folder, the check fails, and good work is
#: closed as unfinished.
DELIVERY_VERIFY_COMMAND = "uv run --all-extras dev-org check"

#: Names the attempts' engine run reads off this module at call time (issue
#: #2209), kept here so a test that replaces one on the service still reaches it.
_RUN_SEAMS = (
    DeliveryRunner,
    GatewayService,
    PUSH_FAILED,
    _load_limits,
    apply_tmux_view,
    attempt_tmp_path,
    default_workspace,
    default_worktrees_root,
    ensure_delivery_workspace,
    issue_records,
    log_store,
    make_policy,
    record_session_start,
)

#: The merge pass the loop's one look (``dev-org start --once``, issue #2303)
#: reads off this module, which the start command hands in as its seams.
_LOOK_SEAMS = (_merge_pass,)


class EntryRecords(DelayRecords, MessageEvents, Protocol):
    """The records every entry uses: what explains a queue delay, and the event log refusals go to."""


class EntryService:
    """The use cases a REST or MCP client can drive, evaluated once here.

    ``queue_delay`` is read-only. ``perform_action`` evaluates the concrete
    action with the caller's verified role against the same ``PolicyEngine``
    the gateway and API use; every call is re-evaluated against current
    policy, and a refusal is logged as an audit event tied to the caller.
    ``source`` labels the entry that drove the call (``"mcp"`` or ``"rest"``)
    so the append-only log records which boundary performed it.
    """

    def __init__(self, *, store: EntryRecords, policy: PolicyEngine, source: str) -> None:
        """Bind the service to the store, the policy, its entry, and the program's one clock (GEN-R44)."""
        self.store = store
        self.policy = policy
        self.source = source
        self._insight = QueueInsight(store=store, clock=Clock().now)

    def queue_delay(self, *, principal: PrincipalContext, task_id: str) -> dict[str, Any]:
        """The reason for a queue delay, within the client's project scope.

        The insight use case reads the task from the store. A task outside the
        client's project scope is treated as unknown rather than revealed.
        """
        task = self.store.get_task(task_id)
        if task is None or not principal.in_scope(
            organization_id=task.organization_id, project_id=task.project_id
        ):
            return {"task_id": task_id, "found": False, "reason": "task is not known in scope"}
        return self._insight.delay_reason(task_id)

    def perform_action(
        self, *, principal: PrincipalContext, action: str, resource: str, task_id: str | None = None
    ) -> dict[str, Any]:
        """Evaluate one write action and refuse it when the client lacks mandate.

        ``task_id`` is optional project scoping the resource; when given and
        the task is known, the call is also checked against the task's project.
        A denied action returns an ``allow=False`` result whose reason and
        policy version come straight from the same ``PolicyEngine`` the API
        client uses, and the refusal is appended to the audit log.
        """
        if task_id is not None:
            task = self.store.get_task(task_id)
            if task is not None and not principal.in_scope(
                organization_id=task.organization_id, project_id=task.project_id
            ):
                return self._refuse(principal, task_id, "action is outside the client's project scope")

        decision = self.policy.evaluate(
            actor=principal.actor_id, role=principal.role, action=action, resource=resource
        )
        if decision.decision != "allow":
            refusal = self._refuse(
                principal,
                task_id,
                decision.rationale,
                policy_version=decision.policy_version,
                requires_approval=decision.decision == "requires approval",
            )
            self._audit(
                principal,
                {
                    "event_type": "access.refused",
                    "action": action,
                    "resource": resource,
                    "task_id": task_id,
                    "decision": decision.decision,
                    "policy_version": decision.policy_version,
                },
            )
            return refusal

        return {
            "allow": True,
            "action": action,
            "resource": resource,
            "rationale": decision.rationale,
            "policy_version": decision.policy_version,
        }

    def _refuse(
        self,
        principal: PrincipalContext,
        task_id: str | None,
        reason: str,
        *,
        policy_version: str | None = None,
        requires_approval: bool = False,
    ) -> dict[str, Any]:
        """A structured refusal with a reason tied to the active policy version."""
        return {
            "allow": False,
            "requires_approval": requires_approval,
            "reason": reason,
            "policy_version": policy_version or self.policy.version,
            "actor": principal.actor_id,
            "task_id": task_id,
        }

    def _audit(
        self,
        principal: PrincipalContext,
        record: dict[str, Any],
    ) -> None:
        """Append one identity-scoped action record to the append-only log.

        ``record`` carries the event type and any event payload; the actor,
        organization, and project always come from the verified context so a
        record cannot misattribute itself, and the source is the entry that
        drove the call.
        """
        event_type = str(record.pop("event_type"))
        self.store.append_event(
            Event(
                id=f"ev-{uuid.uuid4().hex[:12]}",
                event_type=event_type,
                organization_id=principal.organization_id,
                project_id=principal.project_id,
                task_id=record.get("task_id"),
                source=self.source,
                occurred_at=datetime.now(UTC),
                recorded_at=datetime.now(UTC),
                payload={"actor": principal.actor_id, **record},
            )
        )


#: dev-org's own config folder, read from the settings (issue #1038); the
#: follow cursor and trace below live in it.
CONFIG_DIR = settings.CONFIG_DIR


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


_merge_trace_back = _trace_file.merge_back  # the check's merge-back (issue #2076)


def show_board(repo: str) -> LocalBoardAdapter | GitHubAdapter | None:
    """The board ``dev-org show`` reads through the core's board front (issue #3509).

    ``local:<dir>`` is the file-backed board; any other repository is GitHub,
    read as the App, and None when no App credentials are set up here.
    """
    if repo.startswith("local:"):
        return LocalBoardAdapter(board=_local_board(repo.removeprefix("local:")))
    app_id = settings.read_key("GITHUB_APP_ID")
    if not app_id or not settings.PEM_FILE.exists():
        return None
    return GitHubAdapter(app_id=int(app_id), private_key_path=settings.PEM_FILE, repo=repo)


def status_board() -> Callable[[str], list[BoardIssue]]:
    """The board reader ``dev-org status`` and ``health`` hand the core's status door (issue #3519).

    It reads GitHub as the App, or the file-backed board for ``local:<dir>``.
    """
    return _fetch_open_issues


def _gh_path() -> str:
    return shutil.which("gh") or "gh"


def closed_states_reader() -> Callable[[str, AbstractSet[str]], dict[str, str]]:
    """The dependency-state reader ``dev-org ready-check`` hands the board door (issue #3531)."""
    return lambda repo, numbers: _dependency_reads.closed_dependency_states(
        _gh_path(), repo, numbers, run=gh_auth.run_gh
    )


def expert_lines_reader() -> Callable[[str, str], dict[str, int]]:
    """The expert line reader ``dev-org ready-check`` hands the board door (issue #3531)."""
    return lambda repo, body: _expert_reads.expert_lines(_gh_path(), repo, body, run=gh_auth.run_gh)


def show_pull_requests() -> GitHubDirAdapter | None:
    """The pull requests ``dev-org show`` reads: the GitHub seam when one is set, else none."""
    directory = os.environ.get("DEVORG_GITHUB_DIR") or None
    return GitHubDirAdapter(directory) if directory else None


def _work_dry_run(repo: str) -> int:
    """Show what the next delivery would be, without delivering anything.

    Reads the board and runs the loop's own selection, then prints the chosen
    issue — this is how an operator checks the intended order before
    starting the loop (HANDOVER §1; issue #254). The selection is the loop's
    ``pick`` (through ``slice_reasons``), never the weaker ``select``: a
    body that does not follow the slice grammar is refused exactly as the
    loop refuses it, and its grammar reason stays in the dry-run output, so
    the dry run and the loop cannot disagree about what is eligible
    (2026-12-09: a dry run named issues ``pick`` refused all day). When the
    board cannot be read (no GitHub token in CI, for example), it says so
    plainly instead of pretending, so the documented output stays
    deterministic, and exits with code 3: a command that needs the board
    never pretends to have read it (BOARD-R39, CLI-R18).
    """
    try:
        issues = _fetch_open_issues(repo)
    except DeliveryError as error:
        del error  # the reason is variable; the documented line stays fixed
        print(  # noqa: T201
            "dev-org work: would read the board and deliver the next eligible issue; board unreachable here."
        )
        print("dev-org work: dry run, no PR opened.")  # noqa: T201
        return 3
    chosen = pick(issues)
    if chosen is not None:
        print(f"dev-org work: would deliver #{chosen.external_id} [{chosen.title}]")  # noqa: T201
        # The loop's grammar refuses the rest; their reasons are the truth a
        # fresh view must read, so a disagreeing body keeps its reason here.
        for issue in issues:
            if issue.external_id == chosen.external_id:
                continue
            reasons = slice_reasons(issue, issues)
            if reasons:
                print(f"  #{issue.external_id}: " + "; ".join(reasons))  # noqa: T201
        print("dev-org work: dry run, no PR opened.")  # noqa: T201
        return 0
    print("dev-org work: dry run — no clear eligible issue to deliver right now.")  # noqa: T201
    for issue in issues:
        reasons = slice_reasons(issue, issues)
        if reasons:
            print(f"  #{issue.external_id}: " + "; ".join(reasons))  # noqa: T201
    print("dev-org work: dry run, no PR opened.")  # noqa: T201
    return 0


def _delivery_work_measure(
    repo: str,
) -> Callable[[Any], object | None]:
    """A per-delivery work measurement wired into the loop (t-GH-501).

    Returns a callable the ``BoardLoop`` asks once, right after a delivery
    returns, for how much work the resulting PR did: distinct commits and the
    diff size, read from GitHub through the existing gateway. The loop only
    knows the callable (ADR-DEV-012); this seam picks the concrete gateway,
    resolves the delivery's branch from the issue, and reads the open PR by
    it. The best-effort rule is the core contract ``measure_delivery_work``
    (the ``#501`` pattern, A28): an unreadable board, a missing PR, or a
    failed gateway call yields unknown work, never a failure, so measurement
    never stops or slows a delivery.

    The PR is found by branch because at the moment the loop measures it is
    open (a delivered attempt opens one), so its diff and commit count are
    what the attempt produced; ``external_id`` names the issue and the branch
    carries its number and slug.
    """

    def measure(issue: object) -> object | None:
        app_id = settings.read_key("GITHUB_APP_ID")
        if not app_id or not settings.PEM_FILE.exists():
            return None

        def reader(_: object) -> DeliveryWork:
            # The concrete gateway is composed here (ADR-DEV-012); the core
            # measure owns the best-effort contract around the call.
            adapter = GitHubAdapter(app_id=int(app_id), private_key_path=settings.PEM_FILE, repo=repo)
            branch = branch_for_pick(issue)
            pr = adapter.find_pr(branch=branch)
            if pr is None:
                return DeliveryWork()
            return DeliveryWork.from_dict(adapter.pr_work(pr=pr))

        measured = measure_delivery_work(reader, "question")
        return measured.to_dict()

    return measure


#: How much of the trace's end is read for the checks' last measured time: the
#: trace grows to many megabytes, and the newest record is near its end.
_CHECK_TIME_TAIL_BYTES = 8 * 1024 * 1024


def _last_check_time(trace: pathlib.Path) -> int | None:
    """The local checks' last measured time from the end of the trace, or None (t-GH-931).

    None (nothing measured, or an unreadable trace) makes the runner keep its
    ten-minute fallback for the checks.
    """
    try:
        with trace.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - _CHECK_TIME_TAIL_BYTES))
            tail = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    return last_check_time_from(tail.splitlines())


def _delivery_sink() -> MessageSink | None:
    """The delivery sink for channel messages (best-effort).

    The engine adapter's ``deliver_message`` carries a message to a running
    session (OpenCode via steer); the caller (the CLI) chooses the engine,
    per ADR-DEV-012. The adapter needs no session id at construction: the
    channel passes the recipient's session id as ``recipient``.
    """
    try:
        return engine_registry.opencode_adapter()(
            model=_engine_model(),
            engine_env=engine_settings.engine_env(_resolve_engine_key(_engine_model())),
            scratch_root=_scratch_dir(),
        )
    except Exception:  # noqa: BLE001 - a missing sink never fails the channel
        return None


def _gate_privileged(command: str) -> None:
    """Refuse a privileged command outside its mandate; raise when refused.

    The profile mechanism (issue #211): the same program never grants a
    privileged command to a context that lacks the mandate to hold it. A
    session trying ``deliver`` or ``work``, or a node trying the hub's
    durable-log recovery, is refused with the mandate reason naming the command
    and the context, as a "not allowed" answer with exit code 4 (CLI-R6). An
    unverifiable context (no explicit node/session token) is left to the
    command's own store fallback, so the read views the documentation shows
    keep their established degraded output; it is never treated as the hub.
    """
    try:
        profile = resolve_profile()
    except ProfileError:
        return  # unverifiable: no explicit node/session mandate to gate on
    if allowed(profile, command):
        return
    raise cli_errors.not_allowed(
        mandate_reason(profile, command),
        next_step="dev-org --help",
    )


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


def _log_unreadable() -> cli_errors.CliError:
    """The one answer when the durable log cannot be read (CLI-R18, exit 3).

    Every command that needs the log says the same three lines, so "could not
    be read" never looks like "there is nothing" (CLI-R8).
    """
    return cli_errors.unreachable(
        "the log cannot be read",
        why="the durable log store is unreachable",
        next_step="dev-org doctor",
    )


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
        dsn = require_hub_dsn()
        conn = psycopg.connect(dsn)
        return PostgresStore(conn, read_only=read_only)
    except Exception:  # noqa: BLE001 - no durable log reachable
        return None


def _follow_lookback(*, task: str | None, since: str | None, until: str | None) -> int:
    """Show one delivery's (or a time window's) distinct steps from the durable log (#199)."""
    return _follow_watch.follow_lookback(_durable_store(read_only=True), task=task, since=since, until=until)


def _verb(args: argparse.Namespace) -> str:
    """The dispatch verb (deliver or work) for a diagnostic message."""
    return getattr(args, "command", "deliver") or "deliver"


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
        dsn = require_hub_dsn()
        conn = psycopg.connect(dsn)
        return PostgresOperationJournal(store=PostgresStore(conn))
    except Exception:  # noqa: BLE001 - no durable lease reachable; fall back
        return OperationJournal()


def _refuse_delivery(labels: tuple[str, ...], refusal: object) -> NoReturn:
    """Raise a refused delivery so the caller carries its diagnosis onward.

    The three refusal classes an operator can act on (project settings, the
    model/provider, the engine key — t-GH-615) raise a
    :class:`DeliveryRefusedError` instead of printing and returning a bare exit
    code, so the diagnosis is carried as data to the caller: the loop journals
    the error/why/next on ``loop.failed`` and a one-shot command prints and
    journals them. ``labels`` is the tuple that names the refusal's fields
    (for the writer); ``refusal`` is the :class:`DeliveryRefusedError` to raise.
    This lets the caller own what a refusal means, while the delivery entry
    never prints the diagnosis only to the loop's stdout log.
    """
    del labels  # the refusal's fields are its own dataclass, not a label list
    if isinstance(refusal, DeliveryRefusedError):
        raise refusal
    raise DeliveryError(str(refusal)) from None


def _loop_startup_cleanup() -> None:
    """Remove dead attempts' scratch at loop start and say how much it freed.

    A scratch folder whose owner process is gone is removed (t-GH-823 AC2), as is
    every ``tmp/<attempt>`` no running attempt holds (``tmp.swept``, issue #1803);
    the freed bytes go to the follow trace. Best-effort like every trace write.
    """
    swept = sweep_attempt_tmp(
        lambda kind, data: _loop_journal.journal_trace_record({"event_type": kind, "payload": data})
    )
    freed = clean_scratch(_scratch_dir()) + swept[1]
    if freed <= 0:
        return
    _loop_journal.journal_trace_record(
        {
            "event_type": "loop.cleaned_scratch",
            "source": "dev-org-loop",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": {"freed_bytes": freed},
        }
    )


def _loop_disk_pause_reason() -> str | None:
    """Why the loop should pause instead of starting a delivery, or None.

    t-GH-823 AC3: when the work folder's disk or /tmp has less than two
    gigabytes free, a delivery must not start — the engine starts and the
    checks write there. The loop asks this before the first delivery and
    pauses with the reason when it is not None.
    """
    return scratch_pause_reason(_scratch_dir())


def _delivery_clone_remote(repo: str) -> str:
    """The git URL the shared delivery checkout is cloned from (t-GH-848).

    The checkout is a clone of the target repository on the hosting site; the
    entry builds the URL the way the hand-made clone was built. It is one
    function so a test can point it at a local repository and never reach the
    network.
    """
    return f"https://github.com/{repo}.git"


def _refused_exit(refusal: DeliveryRefusedError) -> int:
    """Print and journal one refused delivery; return the refusal exit code (1).

    The one-shot ``dev-org deliver`` path surfaces a refused delivery by
    printing the three lines the entry always formatted (``error:``/``why:``/
    ``next:``) to the operator's terminal, and journals the same three fields
    to the follow trace (t-GH-615) so a later ``dev-org status``/``health``
    sees the cause. Returns 1, the refusal exit code.
    """
    r = refusal.refusal
    print(f"error: {r.error}")  # noqa: T201
    print(f"  why:  {r.why}")  # noqa: T201
    print(f"  next: {r.next}")  # noqa: T201
    _loop_journal.journal_loop_failed(refusal)
    return 1


# The engine run of a delivery is defined in the attempts module (issue #2209);
# the service hands itself in as the seams that run reads at call time, and
# the run keeps its attempt's own temporary folder.
_run_delivery = with_attempt_tmp(functools.partial(_run.run_delivery, sys.modules[__name__]))
_run_delivery_followed = functools.partial(_run.run_delivery_followed, sys.modules[__name__])


def _look_seams(clock: Clock, board_dir: str, github_dir: str, script: str) -> Seams:
    """Build the outside world of one seamed look; the attempt steps know only its shape."""
    board = BoardDirAdapter(board_dir, clock)
    github = GitHubDirAdapter(github_dir, clock)

    def finish(number: str, state: dict[str, Any], look: SeamedLook) -> None:
        finish_attempt(number, state, look, github=github)

    def check(number: str, state: dict[str, Any], look: SeamedLook) -> None:
        advance_checking(number, state, look, board=board, github=github)

    return Seams(
        board=board,
        github=github,
        engine=ScriptedEngine(script, clock),
        clock=clock.now,
        stops=(ScriptError, BoardDirError, GitHubDirError),
        identity=delivery_identity(),
        finish=finish,
        check=check,
    )


def _seamed_look(args: argparse.Namespace, board_dir: str, github_dir: str, script: str) -> int:
    """One seamed look with the board folder, the GitHub folder and the engine script."""
    return start_once_seamed(args, _look_seams(Clock(), board_dir, github_dir, script))


#: The attempt parts loop control's start, restart and update run (issue
#: #2493): the service hands them in, so loop control never imports attempts.
ATTEMPT_PARTS = AttemptParts(load=load_attempts, look=_seamed_look)


__all__ = [
    "DEVORG_TMUX_SERVER",
    "BoardIssue",
    "BoardKeeper",
    "BoardLoop",
    "CheckoutStaleError",
    "CheckoutStatus",
    "DeliveryError",
    "DeliveryRefusedError",
    "Entry",
    "EntryRecords",
    "EntryService",
    "GatewayService",
    "GitHubAdapter",
    "InMemoryStore",
    "IssueFacts",
    "KnowledgeProposal",
    "MessageChannel",
    "PostgresStore",
    "RawTraceTail",
    "ScopeRefusedError",
    "SessionComms",
    "SessionHistory",
    "SessionRegistry",
    "SessionSteer",
    "SteerError",
    "TmuxSessions",
    "UnknownRoleError",
    "WorkView",
    "board_stamp",
    "claude_code_folder",
    "claude_code_projects_path",
    "durable_events",
    "eligible",
    "hub_credentialed",
    "load_trace",
    "opencode_session_store",
    "psycopg",
    "read_trace_records",
    "start_loop",
    "stop_loop",
    "transcript_entries",
    "transcript_supported",
]
