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

import contextlib
import functools
import json
import os
import shutil
import subprocess
import sys
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, NoReturn

import psycopg

from dev_org import cli_shell, gh_auth, settings, workspace_wiring
from dev_org.agents import engine_settings
from dev_org.agents import registry as engine_registry
from dev_org.agents.remote_engine import RemoteEngine, SSHRemoteTransport
from dev_org.agents.session_history import (
    Entry,
    SessionHistory,
    opencode_session_store,
    redact_strict,
    transcript_entries,
    transcript_supported,
)
from dev_org.agents.session_steer import SessionSteer, SteerError
from dev_org.agents.trajrl_adapter import TrajrlAdapter, TrajrlRun
from dev_org.attempts import run as _run
from dev_org.attempts.finish import _advance_checking, _finish_attempt
from dev_org.attempts.records import (
    _issue_records,
    _load_attempts,
)
from dev_org.attempts.steps import SeamedLook, Seams, _start_once_seamed
from dev_org.core import loop_lock as _loop_lock
from dev_org.core.board import (
    BoardIssue,
    eligible,
    pick,
    slice_reasons,
)
from dev_org.core.board_loop import BoardLoop, CheckoutStaleError, CheckoutStatus
from dev_org.core.board_states import BoardKeeper, IssueFacts
from dev_org.core.board_states import stamp as board_stamp
from dev_org.core.branches import branch_for_pick, delivery_branch
from dev_org.core.comm import SessionComms, UnknownRoleError
from dev_org.core.delivery import (
    DeliveryError,
    DeliveryRefusedError,
    DeliveryRunner,
    EngineAdapter,
    clean_scratch,
    default_workspace,
    default_worktrees_root,
    delivery_identity,
    ensure_delivery_workspace,
    live_engine_session_from_trace,
    make_policy,
    scratch_pause_reason,
)
from dev_org.core.delivery.checks import last_check_time_from
from dev_org.core.delivery.git_auth import PUSH_FAILED
from dev_org.core.delivery.workspace import attempt_tmp_path, sweep_attempt_tmp, with_attempt_tmp
from dev_org.core.limits import LimitsError
from dev_org.core.log import (
    DeliveryWork,
    measure_delivery_work,
)
from dev_org.core.message_channel import MessageChannel, MessageSink
from dev_org.core.queue_insight import QueueInsight
from dev_org.core.session_registry import SessionRegistry
from dev_org.core.tmux import DEVORG_TMUX_SERVER, TmuxSessions
from dev_org.core.work_view import WorkView
from dev_org.follow import watch as _follow_watch
from dev_org.follow.trace import _load_trace, _read_trace_records, _TraceTail
from dev_org.follow.watch import _durable_events
from dev_org.gateway.board_dir import BOARD_DIR_ENV, BoardDirAdapter, BoardDirError
from dev_org.gateway.board_read import reads as _board_reads
from dev_org.gateway.clock import Clock
from dev_org.gateway.engine_script import SCRIPT_ENV, ScriptedEngine, ScriptError
from dev_org.gateway.github import GitHubAdapter
from dev_org.gateway.github_dir import GITHUB_DIR_ENV, GitHubDirAdapter, GitHubDirError
from dev_org.gateway.service import GatewayService, OperationJournal
from dev_org.identity import PrincipalContext
from dev_org.knowledge.memory import KnowledgeProposal, ScopeRefusedError
from dev_org.loop_control import restart as _restart
from dev_org.loop_control import start_loop, stop_loop
from dev_org.loop_wiring import merge_pass as _merge_pass
from dev_org.loop_wiring.tmux import _apply_tmux_view, _record_session_start
from dev_org.profile import (
    ProfileError,
    allowed,
    hub_credentialed,
    mandate_reason,
    require_hub_dsn,
    resolve_profile,
)
from dev_org.providers.trajrl import PinnedProgram
from dev_org.settings import engine_model as _engine_model
from dev_org.settings import load_limits as _load_limits
from dev_org.settings import resolve_engine_key as _resolve_engine_key
from dev_org.settings import scratch_dir as _scratch_dir
from dev_org.sinks import records as _sinks
from dev_org.sinks.records import log_store
from dev_org.state import PostgresOperationJournal, forms, generations
from dev_org.state import trace_file as _trace_file
from dev_org.state.models import Event
from dev_org.state.pg_store import PostgresStore
from dev_org.state.store import InMemoryStore

if TYPE_CHECKING:
    import argparse
    import pathlib
    from collections.abc import Callable

    from dev_org.identity import PrincipalContext
    from dev_org.policy.engine import PolicyEngine
    from dev_org.providers.trajrl import PinnedProgram
    from dev_org.state.store import Store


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
    _apply_tmux_view,
    _issue_records,
    _record_session_start,
    attempt_tmp_path,
    default_workspace,
    default_worktrees_root,
    ensure_delivery_workspace,
    log_store,
    make_policy,
)


class EntryService:
    """The use cases a REST or MCP client can drive, evaluated once here.

    ``queue_delay`` is read-only. ``perform_action`` evaluates the concrete
    action with the caller's verified role against the same ``PolicyEngine``
    the gateway and API use; every call is re-evaluated against current
    policy, and a refusal is logged as an audit event tied to the caller.
    ``source`` labels the entry that drove the call (``"mcp"`` or ``"rest"``)
    so the append-only log records which boundary performed it.
    """

    def __init__(self, *, store: Store, policy: PolicyEngine, source: str) -> None:
        """Bind the service to the store, the policy engine, and its entry."""
        self.store = store
        self.policy = policy
        self.source = source
        self._insight = QueueInsight(store=store)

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


#: The dispatch nodes a delivery can run on (ADR-DEV-037; the documented
#: pair-matrix docs/cross-engine-cross-node-matrix.md). ``local`` runs the
#: engine session on this machine; ``targon`` and ``hippius`` run it over ssh
#: on a rented TEE worker node (bittensor compute). The list is the caller's
#: composition surface (ADR-DEV-012), never core knowledge of a transport.
DISPATCH_NODES: tuple[str, ...] = ("local", "targon", "hippius")

#: The environment switch that allows a delivery to run on a rented remote
#: node (issue #292). A rented node costs money, so remote runs stay off
#: until the operator sets this to ``on``; any other value is off.
REMOTE_DISPATCH_SWITCH = "DEVORG_REMOTE_DISPATCH"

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
    raise cli_shell.not_allowed(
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


def _log_unreadable() -> cli_shell.CliError:
    """The one answer when the durable log cannot be read (CLI-R18, exit 3).

    Every command that needs the log says the same three lines, so "could not
    be read" never looks like "there is nothing" (CLI-R8).
    """
    return cli_shell.unreachable(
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


def _delivery_lease(
    *, external_id: str, run_token: str, slug: str | None = None
) -> tuple[str, dict[str, object]]:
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
    # The lease names the delivery branch it will make (delivery_branch,
    # GIT-E8), so dev-org's own record of the branch matches the branch the
    # runner creates: one issue, one branch, and dev-org pushes or deletes
    # only that branch (GIT-R2). The caller passes the issue's slug when it
    # has read the issue; otherwise the fallback ``issue`` still yields a
    # valid delivery branch name.
    claim_key = f"start-{task_id}"
    claim: dict[str, object] = {
        "operation_key": claim_key,
        "actor": "worker-1",
        "operation": "start",
        "payload": {"task_id": task_id, "branch": delivery_branch(external_id, slug=slug)},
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
        dsn = require_hub_dsn()
        conn = psycopg.connect(dsn)
        return PostgresOperationJournal(store=PostgresStore(conn))
    except Exception:  # noqa: BLE001 - no durable lease reachable; fall back
        return OperationJournal()


def _remote_dispatch_enabled() -> bool:
    """Whether the operator has switched remote dispatch on (issue #292).

    Off by default: a run on a rented node costs money, so it needs an
    explicit ``DEVORG_REMOTE_DISPATCH=on`` in the environment of the command.
    """
    return os.environ.get(REMOTE_DISPATCH_SWITCH, "") == "on"


def build_trajrl_sandbox(
    *,
    program: PinnedProgram,
    token: str = "",
    key_file: pathlib.Path | None = None,
    passphrase_file: pathlib.Path | None = None,
) -> TrajrlAdapter:
    """A TrajRL ``SandboxIO`` for the pinned program (issue #348).

    The caller (here, the hub's service layer) supplies the pinned copy and
    the secret-carrying paths; the adapter never invents them. ``program`` is
    dev-org's own copy of the vendor CLI; ``token`` is the sign-in token that
    reaches the program by environment only; ``key_file`` and
    ``passphrase_file`` are paths the program reads itself. Choosing the
    adapter is the caller's job (ADR-DEV-012): the core knows only
    ``SandboxIO``.
    """
    return TrajrlAdapter(
        TrajrlRun(
            program=program,
            token=token,
            key_file=key_file,
            passphrase_file=passphrase_file,
        )
    )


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


def _dispatched_engine(
    args: argparse.Namespace, *, delegate: EngineAdapter, node_id: str
) -> EngineAdapter | None:
    """The engine routed to a named remote node, or None with the reason printed.

    Two refusals, neither of which runs the engine locally instead. Remote
    runs are off until the operator switches them on (issue #292): a rented
    node costs money, so a switched-off node is refused by name before any
    transport is built. A switched-on node that cannot be dispatched (no ssh)
    is a concrete blockage (issue #201). The caller releases its lease.
    """
    if not _remote_dispatch_enabled():
        print(  # noqa: T201
            f"dev-org {_verb(args)}: node {node_id} is switched off; a run on a rented "
            f"node costs money and stays off until {REMOTE_DISPATCH_SWITCH}=on is set; "
            "not running locally instead."
        )
        return None
    dispatched = _remote_engine(delegate=delegate, node_id=node_id)
    if dispatched is None:
        print(  # noqa: T201
            f"dev-org {_verb(args)}: node {node_id} is not available for a remote dispatch; "
            "no ssh transport or no delegated engine; not running locally instead."
        )
    return dispatched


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


def _journal_loop_failed(refusal: DeliveryRefusedError) -> None:
    """Journal one refused delivery to the follow trace, best-effort (t-GH-615).

    Writes the ``loop.failed`` record the view reads back with the refusal's
    three fields (``error``, ``why``, ``next``), shaped exactly like the loop
    writer's own record so it merges into one work-view row. Best-effort, like
    every trace write (A28): a failure to journal never changes the refusal.
    The one-shot ``dev-org deliver`` path journals here so a lone refusal is
    observable in ``dev-org status``/``health`` after the fact.
    """
    trace = CONFIG_DIR / "follow.jsonl"
    number = str(refusal.refusal.external_id or "").removeprefix("GH-")
    task_id = f"t-GH-{number}" if number else ""
    record = {
        "event_type": "loop.failed",
        "task_id": task_id,
        "title": str(refusal.refusal.external_id or ""),
        "source": "dev-org-loop",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {
            "external_id": refusal.refusal.external_id,
            **refusal.refusal.to_dict(),
        },
    }
    try:
        with trace.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
    except OSError:
        return


def _journal_trace_record(record: dict[str, object]) -> None:
    """Append one record to the follow trace and, best-effort, the durable log.

    The record is shaped exactly like the loop's own events (the same
    ``follow.jsonl`` the loop and the engine append to), so ``dev-org follow``,
    ``status`` and ``health`` read the entry's repairs and failures with the
    same rows as everything else (t-GH-848). The durable log gets the same
    record when it is reachable; when it is not, the trace alone stays the
    recovery copy. Best-effort like every trace write (A28): a failure to
    write never changes the delivery.
    """
    trace = CONFIG_DIR / "follow.jsonl"
    try:
        trace.parent.mkdir(parents=True, exist_ok=True)
        with trace.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
    except OSError:
        return
    durable = _sinks.durable_event_sink()
    if durable is not None:
        try:
            durable(record)
        except Exception:  # noqa: BLE001 - a durable-log write never fails the delivery
            return


def _loop_startup_cleanup() -> None:
    """Remove dead attempts' scratch at loop start and say how much it freed.

    A scratch folder whose owner process is gone is removed (t-GH-823 AC2), as is
    every ``tmp/<attempt>`` no running attempt holds (``tmp.swept``, issue #1803);
    the freed bytes go to the follow trace. Best-effort like every trace write.
    """
    swept = sweep_attempt_tmp(lambda kind, data: _journal_trace_record({"event_type": kind, "payload": data}))
    freed = clean_scratch(_scratch_dir()) + swept[1]
    if freed <= 0:
        return
    _journal_trace_record(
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


def _journal_delivery_ended(
    external_id: str,
    reason: str,
    *,
    why: str | None = None,
    next_step: str | None = None,
) -> None:
    """Journal one delivery that ended before a pull request, so the watch sees it.

    A delivery that ends before the engine starts — a missing or uncloneable
    shared checkout, a runner failure, a lease held by another worker — used to
    reach only the delivery process's stdout, which the night watch's rotated
    log lost (2026-12-13: #754 and #284 died with result 1 and nothing said
    why; on 2026-12-14 the same silence hid the lost checkout). Today the
    entry writes the reason as the same ``delivery.ended`` event the runner
    writes for an in-run end (t-GH-851), so every way a delivery ends names
    the step, the reason and that no pull request was opened, and ``follow``
    shows it as one line. ``why`` and ``next_step`` ride along when the
    failure is one an operator can act on (the t-GH-615 diagnosis shape).
    """
    number = str(external_id or "").removeprefix("GH-")
    task_id = f"t-GH-{number}" if number else ""
    payload: dict[str, object] = {
        "issue": external_id,
        "attempt": 1,
        "step": "start",
        "reason": reason,
        "pr": None,
        "pr_opened": False,
    }
    if why is not None:
        payload["why"] = why
    if next_step is not None:
        payload["next"] = next_step
    record: dict[str, object] = {
        "event_type": "delivery.ended",
        "task_id": task_id,
        "title": external_id,
        "source": "dev-org-loop",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": payload,
    }
    _journal_trace_record(record)


def _journal_checkout_recreated(external_id: str, workspace: pathlib.Path, repo: str) -> None:
    """Journal one shared-checkout recreation to the trace (t-GH-848).

    The delivery cloned the shared checkout again because it was missing or
    broken; the trace keeps that repair, so ``follow`` shows the delivery did
    not silently start on an empty tree.
    """
    number = str(external_id or "").removeprefix("GH-")
    task_id = f"t-GH-{number}" if number else ""
    record: dict[str, object] = {
        "event_type": "delivery.checkout_recreated",
        "task_id": task_id,
        "title": external_id,
        "source": "dev-org-loop",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {
            "external_id": external_id,
            "workspace": str(workspace),
            "repo": repo,
            "text": "the shared delivery checkout was recreated from the repository",
        },
    }
    _journal_trace_record(record)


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
    _journal_loop_failed(refusal)
    return 1


@with_attempt_tmp
def _run_delivery(
    args: argparse.Namespace,
    *,
    external_id: str,
    _delivered: Callable[[dict[str, object]], None] | None = None,
) -> int:
    """Shared delivery setup and run; the exit code (it lives in the attempts module, issue #2209)."""
    return _run.run_delivery(sys.modules[__name__], args, external_id=external_id, _delivered=_delivered)


def _run_delivery_followed(args: argparse.Namespace, *, external_id: str) -> int:
    """``dev-org deliver <issue> --wait``: the delivery, followed to its end."""
    return _run.run_delivery_followed(sys.modules[__name__], args, external_id=external_id)


# -- the GEN-R44 seams: one look with the board folder, the scripted engine,
# -- the GitHub folder and the clock (CLI-R39, BOARD-R27)


def _refuse_start(locked: _loop_lock.Refusal) -> int:
    """Print a GEN-R36 refusal (GEN-E8's shape) and exit with code 1.

    ``locked`` is the :class:`~dev_org.core.loop_lock.Refusal` naming the
    generation that stands in the way. The message names that generation and,
    when a delivery is known to be in flight, the attempt. A refusal exits 1,
    like every refusal (DEL-E8).
    """
    print(f"error: generation {locked.generation} still has a delivery running")  # noqa: T201
    if locked.running:
        print(f"  why:  {locked.running}; two loops never work the same board")  # noqa: T201
    else:
        print(  # noqa: T201
            "  why:  a live loop of generation "
            f"{locked.generation} runs the board; two loops never work the same board"
        )
    print("  next: dev-org status")  # noqa: T201
    return 1


def _attempts_running_line() -> Callable[[], str | None]:
    """A line naming a delivery still in flight in the shared state folder, or None.

    ``dev-org start`` reads the same ``attempts.json`` the seamed loop keeps in
    the state folder of DEL-R28 (GEN-R37). A delivery that is not ``done`` is
    still running; its line feeds the GEN-R36 refusal's ``why`` (GEN-E8) and
    names the attempt another generation's loop is on.
    """
    state_dir = forms.state_dir()
    attempts = _load_attempts(state_dir)

    def running() -> str | None:
        for number in sorted(attempts, key=lambda n: int(n) if str(n).isdigit() else 0):
            state = attempts[number]
            if state.get("phase") == "done":
                continue
            attempt = state.get("attempt") or 1
            since = state.get("started_at") or "unknown"
            title = state.get("title") or ""
            return f"#{number}, attempt {attempt}, since {since}{f' ({title})' if title else ''}"
        return None

    return running


def start_once(args: argparse.Namespace) -> int:
    """``dev-org start --once``: one look at the board, then stop (CLI-R39).

    With the seams of GEN-R44 set — ``DEVORG_BOARD_DIR``, ``DEVORG_ENGINE_SCRIPT``
    and ``DEVORG_GITHUB_DIR`` — the look reads the board folder, plays every
    scripted step due by the clock's time (``DEVORG_CLOCK``), finishes, merges
    and cleans up what the clock allows, and exits; the next call with a
    later clock goes on from the state it left. Without the seams the real
    board and the real engine remain the default, and the look is one pass
    of the loop ``work`` runs.
    """
    if getattr(args, "dry_run", False):
        print("dev-org start: dry run — the loop would look once at the board and stop.")  # noqa: T201
        return 0
    # GEN-R36: two loops never work the same board. A start refuses while the
    # one loop lock, shared by every generation (DEL-R28), names a live loop of
    # another generation, or an attempt of it still runs: it names that
    # generation and exits with code 1, as refusals do (GEN-E8).
    refusal = _loop_lock.refuse(
        generations.program_version(),
        attempts_running=_attempts_running_line(),
    )
    if refusal is not None:
        return _refuse_start(refusal)
    board_dir = os.environ.get(BOARD_DIR_ENV, "").strip()
    if not board_dir:
        return _start_once_default(args)
    script = os.environ.get(SCRIPT_ENV, "").strip()
    github_dir = os.environ.get(GITHUB_DIR_ENV, "").strip()
    missing = [name for name, value in ((SCRIPT_ENV, script), (GITHUB_DIR_ENV, github_dir)) if not value]
    if missing:
        named = ", ".join(missing)
        message = "dev-org start: the board folder seam also needs the engine and GitHub seams; "
        message += f"missing: {named}"
        print(message)  # noqa: T201
        return 1
    return _start_once_seamed(args, _look_seams(Clock(), board_dir, github_dir, script))


def _look_seams(clock: Clock, board_dir: str, github_dir: str, script: str) -> Seams:
    """Build the outside world of one seamed look; the attempt steps know only its shape."""
    board = BoardDirAdapter(board_dir, clock)
    github = GitHubDirAdapter(github_dir, clock)

    def finish(number: str, state: dict[str, Any], look: SeamedLook) -> None:
        _finish_attempt(number, state, look, github=github)

    def check(number: str, state: dict[str, Any], look: SeamedLook) -> None:
        _advance_checking(number, state, look, board=board, github=github)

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


def _start_once_default(args: argparse.Namespace) -> int:
    """One look with the real board and the real engine: the default (GEN-R44).

    The seams exist so a test can stand in for the outside world; with no
    seam set, the look is the same one pass ``work`` runs: fetch the open
    issues from the real board, choose, and deliver with the real engine.
    """
    print("dev-org start: the loop looked once and stopped")  # noqa: T201

    # At start the loop removes scratch a dead attempt left, and pauses instead
    # of starting when the work folder's disk or /tmp is too full (t-GH-823
    # AC2/AC3), so a full mount never spends a delivery budget.
    _loop_startup_cleanup()
    pause = _loop_disk_pause_reason()
    if pause is not None:
        print(f"dev-org start: {pause}")  # noqa: T201
        return 1

    def deliver(issue: BoardIssue) -> object:
        # The loop's ``loop.delivered`` names the pull request when one was
        # opened (t-GH-851 AC3): return the runner's result so the loop reads
        # the PR off it, while ``_run_delivery`` keeps its exit-code contract.
        holder: list[object] = []

        def _capture(result: dict[str, object]) -> None:
            holder.append(result)

        code = _run_delivery(args, external_id=f"GH-{issue.external_id}", _delivered=_capture)
        return holder[0] if holder else code

    # The number of deliveries that run at once is a ``[limits]`` setting
    # (DEL-R11); an explicit ``--max-concurrent`` overrides it, and a bad
    # settings file stops the look before it starts anything (AC2).
    try:
        start_limits = _load_limits()
    except LimitsError as error:
        print(f"dev-org start: {error}")  # noqa: T201
        return 1
    concurrent = (
        int(args.max_concurrent)
        if getattr(args, "max_concurrent", None) is not None
        else start_limits.running_at_once
    )
    loop = BoardLoop(
        fetch=lambda: _fetch_open_issues(args.repo),
        deliver=deliver,
        on_event=_merge_pass.loop_event_sink(),
        max_concurrent=concurrent,
        measure_delivery=_delivery_work_measure(args.repo),
    )
    chosen = loop.run_once()
    if chosen is None:
        print("dev-org start: no clear eligible issue to deliver right now.")  # noqa: T201
        return 0
    return 0


# -- the loop's switches: start, stop, one look, and one issue's stop
def live_session_count() -> int:
    """How many engine sessions dev-org itself runs right now.

    A session is live when dev-org owns an ``opencode acp`` process (one it
    put its owner mark on), or the durable trace still records an open engine
    session, or the shared attempts folder names a delivery that is not done.
    Any one of the three means an engine is mid-delivery, so an upgrade must
    wait. The operator's own interactive OpenCode session carries no owner
    mark, so it is never counted (2026-12-08 decision).
    """
    count = 0
    with contextlib.suppress(Exception):  # an unreadable process table is no session
        count += len(workspace_wiring.engine_processes())
    with contextlib.suppress(Exception):  # an unreadable trace is no live session
        session = live_engine_session_from_trace(CONFIG_DIR / "follow.jsonl")
        if session is not None:
            count += 1
    with contextlib.suppress(Exception):  # an unreadable attempts folder is no session
        running = _attempts_running_line()()
        if running is not None:
            count += 1
    return count


def _live_drain_detail() -> str:
    """What keeps dev-org from a clean drain, as a ``not yet`` line, or ``""``.

    The safe moment is: no dev-org-owned ``opencode acp``/``serve`` engine
    process and no live delivery in the shared attempts or the follow trace —
    the same three sources ``live_session_count`` counts, so the wait and the
    count can never disagree. A stale ``devorg-`` tmux view is never live: a
    finished delivery leaves its view behind (TMUX-R8) and the next
    reconciliation removes it, so an empty process/attempt/trace means the
    drain is clean even while the view lingers. The line names the delivery
    and how old it is, for the ``not yet — <delivery> is running (attempt
    <id>, <age>)`` report.
    """
    with contextlib.suppress(Exception):  # an unreadable trace is no detail
        session = live_engine_session_from_trace(CONFIG_DIR / "follow.jsonl")
        if session is not None:
            task = str(session.get("task_id") or "?")
            attempt = str(session.get("attempt_id") or "?")
            age = _restart.age_s(session.get("started_epoch"))
            return f"{task} is running (attempt {attempt}, {age})"
    with contextlib.suppress(Exception):  # an unreadable attempts folder is no detail
        running = _attempts_running_line()()
        if running is not None:
            return f"{running} still runs"
    with contextlib.suppress(Exception):  # an unreadable process table is no detail
        processes = workspace_wiring.engine_processes()
        if processes:
            word = "process" if len(processes) == 1 else "processes"
            return f"{len(processes)} engine {word} still live"
    return ""


def update_engine(args: argparse.Namespace) -> int:
    """``dev-org update``, with this service's count of live sessions handed in."""
    return _restart.update_engine(args, live_count=live_session_count)


def restart(args: argparse.Namespace) -> int:
    """``dev-org restart``, with this service's live checks handed in."""
    return _restart.restart(args, live_count=live_session_count, live_detail=_live_drain_detail)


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
    "EntryService",
    "InMemoryStore",
    "IssueFacts",
    "KnowledgeProposal",
    "MessageChannel",
    "PostgresStore",
    "ScopeRefusedError",
    "SessionComms",
    "SessionHistory",
    "SessionRegistry",
    "SessionSteer",
    "SteerError",
    "TmuxSessions",
    "UnknownRoleError",
    "WorkView",
    "_TraceTail",
    "_durable_events",
    "_load_trace",
    "_read_trace_records",
    "board_stamp",
    "eligible",
    "hub_credentialed",
    "opencode_session_store",
    "psycopg",
    "redact_strict",
    "start_loop",
    "start_once",
    "stop_loop",
    "transcript_entries",
    "transcript_supported",
]
