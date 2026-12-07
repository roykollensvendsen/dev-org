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
import contextvars
import dataclasses
import hashlib
import json
import os
import pathlib
import shlex
import shutil
import signal
import subprocess
import sys
import tomllib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import psycopg

from dev_org import cli_shell, cli_view
from dev_org.agents.acp_adapter import OWNER_ENV, OpenCodeApcAdapter
from dev_org.agents.remote_engine import RemoteEngine, SSHRemoteTransport
from dev_org.agents.session_history import (
    SessionHistory,
    opencode_session_store,
    transcript_supported,
)
from dev_org.agents.session_steer import SessionSteer, SteerError
from dev_org.core.board import BoardIssue, eligible, parse_blocked_by, select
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
from dev_org.core.log import FileLogStore
from dev_org.core.message_channel import MessageChannel
from dev_org.core.queue_insight import QueueInsight
from dev_org.core.reconcile import ReconcileOperation, Reconciler
from dev_org.core.session_registry import SessionRegistry
from dev_org.core.tmux_sessions import TmuxSessions
from dev_org.core.work_view import WorkView
from dev_org.core.work_view import _describe as _describe_payload
from dev_org.gateway.github import GitHubAdapter
from dev_org.gateway.local import LocalBoard, LocalBoardAdapter
from dev_org.gateway.service import GatewayService, OperationJournal
from dev_org.identity import IdentityDeniedError, PrincipalContext, verify_identity
from dev_org.knowledge.memory import KnowledgeProposal, ScopeRefusedError
from dev_org.profile import (
    DEFAULT_HUB_DSN,
    ProfileError,
    allowed,
    hub_credentialed,
    mandate_reason,
    resolve_profile,
)
from dev_org.reconcilers import (
    BranchWithoutPrReconciler,
    EngineWithoutOwnerReconciler,
    StaleStopMarkerReconciler,
    StoreLockReconciler,
    WorktreeWithoutDeliveryReconciler,
)
from dev_org.state import PostgresOperationJournal
from dev_org.state.models import Attempt, Event, Task
from dev_org.state.pg_store import PostgresStore
from dev_org.state.store import InMemoryStore

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    from dev_org.identity import PrincipalContext
    from dev_org.policy.engine import PolicyEngine
    from dev_org.state.store import Store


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


#: The dispatch nodes a delivery can run on (ADR-DEV-018; the documented
#: pair-matrix docs/cross-engine-cross-node-matrix.md). ``local`` runs the
#: engine session on this machine; ``targon`` and ``hippius`` run it over ssh
#: on a rented TEE worker node (bittensor compute). The list is the caller's
#: composition surface (ADR-DEV-012), never core knowledge of a transport.
DISPATCH_NODES: tuple[str, ...] = ("local", "targon", "hippius")

#: The environment switch that allows a delivery to run on a rented remote
#: node (issue #292). A rented node costs money, so remote runs stay off
#: until the operator sets this to ``on``; any other value is off.
REMOTE_DISPATCH_SWITCH = "DEVORG_REMOTE_DISPATCH"

#: dev-org's own config, where the GitHub App id and the repo live.
CONFIG_DIR = pathlib.Path.home() / ".config" / "dev-org"
KEYS_FILE = CONFIG_DIR / "keys.env"
PEM_FILE = CONFIG_DIR / "dev-org-app.pem"
#: The project settings (DEL-E16): ``[project]`` names the engine, model and
#: node every attempt runs with. The model there is the one a delivery uses;
#: there is no fallback to the engine's own default (DEL-R41).
PROJECT_SETTINGS_FILE = CONFIG_DIR / "config.toml"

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
        print("dev-org work: dry run, no PR opened.")  # noqa: T201
        return 0
    print(f"dev-org work: would deliver #{chosen.external_id} [{chosen.title}]")  # noqa: T201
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


def log_store(place: str | pathlib.Path | None = None) -> FileLogStore:
    """The one log store, from the one log setting (LOG-R2, LOG-R9).

    This composition root (ADR-DEV-013) chooses the concrete store: the
    core contract in :mod:`dev_org.core.log` knows the record shape, the
    closed catalogue and the order, never where the store lives. The
    place comes from ``place``, else the ``DEVORG_LOG_DIR`` setting,
    else the operator default. Writers that run under a test are
    refused at the operator's place by the store itself.
    """
    return FileLogStore(place)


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


def _reconcile_hook(repo: str) -> Callable[[bool], list[object]]:
    """The loop's startup leftover-state step (t-GH-255).

    Composes the concrete reconcilers from the operation's real sources and
    returns a callable the loop runs once before its first cycle. Calling it
    with ``dry_run=True`` lists every leftover without changing anything; with
    ``False`` (the default) it repairs each and emits one event per repair, so
    the startup cleanup sits on the same audit timeline as the loop's work.
    Best-effort: if a source is unreachable (no durable store, no git), the
    affected kinds are not checked and nothing is claimed about them — a dry
    run stays deterministic without a live board (issue #254's dry-run rule).
    """
    reconcilers = _compose_reconcilers(repo)

    def reconcile(dry_run: bool) -> list[object]:  # noqa: FBT001 - matched to the loop's Callable[[bool], ...] type
        operation = ReconcileOperation(reconcilers=reconcilers, on_event=_loop_event_sink())
        leftovers = operation.run(dry_run=dry_run)
        for leftover in leftovers:
            print(  # noqa: T201
                f"dev-org work: reconcile [{leftover.kind}] {leftover.id}: "
                f"{leftover.detail} ({'listed' if dry_run else 'repaired'})"
            )
        return [leftover.id for leftover in leftovers]

    return reconcile


def _delivery_branches(repo: str) -> list[str]:
    """Every ``devorg-*`` delivery branch in the local clone, or [] on failure."""
    git = shutil.which("git")
    if git is None:
        return []
    try:
        probe = subprocess.run(  # noqa: S603 - git with our own arguments
            [git, "-C", repo, "branch", "--list", "devorg-*"],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except OSError:
        return []
    return [line.strip() for line in probe.stdout.splitlines() if line.strip()]


def _branch_has_pr(branch: str) -> bool:
    """Whether a delivery branch has an open PR; True when gh is unavailable."""
    gh = shutil.which("gh")
    if gh is None:
        return True  # no way to check: do not discard anything
    probe = subprocess.run(  # noqa: S603 - gh with our own arguments
        [gh, "pr", "list", "-R", "roykollensvendsen/dev-org", "--head", branch, "--json", "number"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    return bool(probe.stdout.strip() and probe.stdout.strip() != "[]")


def _discard_branch(repo: str, branch: str) -> None:
    """Delete a delivery branch locally; best-effort."""
    git = shutil.which("git")
    if git is None:
        return
    try:
        subprocess.run(  # noqa: S603 - git with our own arguments
            [git, "-C", repo, "branch", "-D", branch],
            capture_output=True,
            check=False,
            timeout=30,
        )
    except OSError:
        return


def _worktree_list(repo: str) -> list[tuple[str, str]]:
    """Every ``(path, branch)`` worktree in the clone, or [] on failure."""
    git = shutil.which("git")
    if git is None:
        return []
    try:
        probe = subprocess.run(  # noqa: S603 - git with our own arguments
            [git, "-C", repo, "worktree", "list", "--porcelain"],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except OSError:
        return []
    out: list[tuple[str, str]] = []
    path, branch = "", ""
    for line in probe.stdout.splitlines():
        if line.startswith("worktree "):
            if path:
                out.append((path, branch))
            path = line.split(" ", 1)[1]
            branch = ""
        elif line.startswith("branch "):
            branch = line.split(" ", 1)[1].replace("refs/heads/", "")
    if path:
        out.append((path, branch))
    return out


def _worktree_live(path: str) -> bool:
    """Whether a worktree path is the cwd of any running process."""
    proc = pathlib.Path("/proc")
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cwd = entry.joinpath("cwd").resolve()
        except OSError:
            continue
        if str(cwd) == path:
            return True
    return False


def _remove_worktree(repo: str, path: str) -> None:
    """Remove a git worktree; best-effort."""
    git = shutil.which("git")
    if git is None:
        return
    try:
        subprocess.run(  # noqa: S603 - git with our own arguments
            [git, "-C", repo, "worktree", "remove", path, "--force"],
            capture_output=True,
            check=False,
            timeout=30,
        )
    except OSError:
        return


#: Where the kernel shows every process. A test points this at a made-up tree.
_PROC = pathlib.Path("/proc")


def _engine_owner(process_id: str) -> str | None:
    """Who started an engine process: its live starter, "" when that is gone, None when unmarked.

    The answer comes from the owner mark the adapter puts in the environment of
    every engine it starts. No mark means somebody else started the process,
    and so does an environment that cannot be read: what cannot be proven ours
    is not ours to stop.
    """
    try:
        environment = (_PROC / process_id / "environ").read_bytes()
    except OSError:
        return None
    for entry in environment.split(b"\0"):
        name, _, value = entry.partition(b"=")
        if name == OWNER_ENV.encode():
            starter = value.decode(errors="replace")
            alive = starter.isdigit() and (_PROC / starter).exists()
            return starter if alive else ""
    return None


def _engine_processes() -> list[tuple[str, str]]:
    """Every engine process this program started, with its starter while that lives.

    An engine without the owner mark is left out, so the clean-up never sees
    it. An engine whose starter is gone comes back with an empty owner, which
    is what makes it a leftover. [] when ``ps`` cannot be run.
    """
    ps = shutil.which("ps")
    if ps is None:
        return []
    try:
        probe = subprocess.run(  # noqa: S603 - ps with our own arguments
            [ps, "-eo", "pid=,args="],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except OSError:
        return []
    found: list[tuple[str, str]] = []
    for line in probe.stdout.splitlines():
        if "opencode acp" in line or "opencode serve" in line:
            parts = line.strip().split(None, 1)
            if not parts:
                continue
            owner = _engine_owner(parts[0])
            # RULE: the clean-up stops only an engine this program started
            if owner is not None:
                found.append((parts[0], owner))
    return found


def _kill_process(process_id: str) -> None:
    """Stop an engine process; best-effort."""
    try:
        os.kill(int(process_id), 9)
    except OSError, ValueError:
        return


def _compose_reconcilers(repo: str) -> list[Reconciler]:
    """Wire the concrete reconcilers for the loop's startup step.

    Each leftover kind is one :class:`Reconciler` over a real source. A kind
    whose source is not reachable in this context yields nothing, so a dry run
    and a cold start do not invent leftovers (issue #254). ``repo`` names the
    git repository for the branch and worktree checks.
    """
    # Expired durable locks, from the store when it is reachable.
    store = _durable_store(read_only=True) or InMemoryStore()
    reconcilers: list[Reconciler] = [
        StoreLockReconciler(store=store, clock=datetime.now),
        BranchWithoutPrReconciler(
            branches=lambda: _delivery_branches(repo),
            has_pr=_branch_has_pr,
            discard=lambda branch: _discard_branch(repo, branch),
        ),
        WorktreeWithoutDeliveryReconciler(
            worktrees=lambda: _worktree_list(repo),
            is_live=_worktree_live,
            remove=lambda path: _remove_worktree(repo, path),
        ),
        EngineWithoutOwnerReconciler(
            processes=_engine_processes,
            kill=_kill_process,
        ),
        StaleStopMarkerReconciler(
            marker_path=str(STOP_MARKER),
            exists=lambda _p: STOP_MARKER.exists(),
        ),
    ]
    return reconcilers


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


#: The running loop's process id, written when `dev-org start` launches it.
LOOP_PID = CONFIG_DIR / "loop.pid"


def _issue_stop_marker(issue: int) -> pathlib.Path:
    """The marker `dev-org stop <issue>` writes and `dev-org deliver` clears.

    One file per issue: the delivery of that issue watches it (the engine
    adapter polls at its own cadence), and the selection skips an issue that
    carries one, so a stopped attempt is not picked again until the operator
    asks for it with `dev-org deliver <issue>` (CLI-R37, DEL-R45).
    """
    return CONFIG_DIR / f"stop-{issue}"


def _write_issue_stop(issue: int) -> None:
    """Ask one issue's running attempt to end; idempotent."""
    marker = _issue_stop_marker(issue)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("", encoding="utf-8")


def _clear_issue_stop(issue: int) -> None:
    """Take back a per-issue stop, when `dev-org deliver <issue>` is asked."""
    with contextlib.suppress(OSError):
        _issue_stop_marker(issue).unlink()


def _held_issues() -> set[str]:
    """The issues whose attempt the operator stopped, as the board names them."""
    held: set[str] = set()
    try:
        markers = CONFIG_DIR.glob("stop-*")
    except OSError:
        return held
    for marker in markers:
        suffix = marker.name.removeprefix("stop-")
        if suffix.isdigit():
            held.add(suffix)
    return held


def _attempt_workspace(issue: int) -> pathlib.Path:
    """Where one issue's attempt works: the delivery worktree of its branch."""
    branch = delivery_branch(f"t-GH-{issue}")
    return default_worktrees_root() / branch


def _attempt_running(issue: int) -> bool:
    """Whether a live process still works in the issue's attempt worktree."""
    workspace = _attempt_workspace(issue)
    return workspace.exists() and _worktree_live(str(workspace))


def _running_issues() -> list[int]:
    """The issues whose attempt worktree has a live process, in issue order."""
    root = default_worktrees_root()
    try:
        entries = list(root.iterdir())
    except OSError:
        return []
    found: list[int] = []
    for entry in entries:
        name = entry.name
        if not (name.startswith("devorg-t-GH-") and name.endswith("-fix")):
            continue
        number = name.removeprefix("devorg-t-GH-").removesuffix("-fix")
        if number.isdigit() and _worktree_live(str(entry)):
            found.append(int(number))
    return sorted(found)


def _end_attempt(issue: int) -> list[str]:
    """Stop the engine processes of one issue's attempt; the kept work stays.

    Only an engine process this program started, working in the issue's own
    worktree, is stopped (DEL-R45): no other delivery and no other process is
    touched. The working copy and the branch are left exactly as they are, so
    the next attempt continues from them (DEL-R37).
    """
    workspace = _attempt_workspace(issue)
    ended: list[str] = []
    for process_id, _owner in _engine_processes():
        try:
            cwd = (_PROC / process_id / "cwd").resolve()
        except OSError:
            continue
        if str(cwd).startswith(str(workspace)):
            _kill_process(process_id)
            ended.append(process_id)
    return ended


def _loop_pid() -> int | None:
    """The recorded loop process id, when it still names a live process."""
    try:
        pid = int(LOOP_PID.read_text().strip())
    except OSError, ValueError:
        return None
    try:
        os.kill(pid, 0)
    except OSError:
        return None
    return pid


def _loop_started_at() -> datetime | None:
    """When the recorded loop process was started, from its pid file."""
    try:
        return datetime.fromtimestamp(LOOP_PID.stat().st_mtime).astimezone()
    except OSError:
        return None


def _spawn_loop(args: argparse.Namespace) -> int | None:
    """Start `dev-org work --loop` as a detached process; its pid or None.

    The loop outlives the command that started it, in its own session, so
    `dev-org start` returns at once (CLI-R26). This is the one seam a test
    replaces: the suite must never start a real loop, which would start real
    engines.
    """
    command = shutil.which("dev-org")
    argv = (
        [command]
        if command
        else [sys.executable, "-c", "from dev_org.cli import main; raise SystemExit(main())"]
    )
    argv += ["work", "--loop", "--repo", args.repo]
    try:
        process = subprocess.Popen(  # noqa: S603 - the dev-org command itself
            argv,
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
    except OSError:
        return None
    try:
        LOOP_PID.parent.mkdir(parents=True, exist_ok=True)
        LOOP_PID.write_text(f"{process.pid}\n", encoding="utf-8")
    except OSError:
        pass
    return process.pid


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
    read = _read_note()
    steps = _collapse_steps(events)
    identity = steps[-1].identity if steps else None
    lines = _fitted_lines(_render_follow_lines(events), wrap=not watch)
    if not watch:
        print(f"dev-org follow: {len(events)} event(s) {what} ({len(steps)} distinct step(s)){read}")  # noqa: T201
        for line in lines:
            print(line)  # noqa: T201
        return identity

    # Live mode: show the summary once, then keep the last line in place as it
    # advances. The foreground loop clears the spinner line before each refresh,
    # so the summary is the first thing an empty terminal shows.
    if state is None:
        state = _FollowWatchState()
    if not state.summary_shown:
        print(f"dev-org follow: {len(events)} event(s) {what} ({len(steps)} distinct step(s)){read}")  # noqa: T201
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
        print(f"dev-org follow: {len(steps)} distinct step(s) for {task}{_read_note()}")  # noqa: T201
    else:
        print(  # noqa: T201
            f"dev-org follow: {len(steps)} distinct step(s)"
            + (f" from {since}" if since else "")
            + (f" to {until}" if until else "")
            + _read_note()
        )
    for line in _fitted_lines(_render_follow_lines(events)):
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
        dsn = os.environ.get("DEVORG_PG_DSN", DEFAULT_HUB_DSN)
        conn = psycopg.connect(dsn)
        return PostgresStore(conn, read_only=read_only)
    except Exception:  # noqa: BLE001 - no durable log reachable
        return None


def _can_steer(role: str) -> bool:
    """Whether a verified role may send operator input into a live session.

    Steering is a write to a running session (section 8.9, A83): reads are
    never write authority. Only a role whose access level reaches work (an
    operator, approver, or worker) may steer; a role with only read access
    (an observer, or an unknown role) is refused before any engine write.
    """
    # Imported lazily: ``dev_org.mcp`` re-exports the MCP service, which
    # imports this module, so a top-level import would close a cycle.
    from dev_org.mcp.registry import AccessLevel, role_access_level  # noqa: PLC0415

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


def _operator_scope(args: argparse.Namespace, *, verb: str) -> PrincipalContext:
    """Verify the ---actor/---project identity and project scope for a command.

    The operator surfaces (transcript read, steering) require a caller who
    presents a verified identity and a project scope (section 3.2). Returns
    the verified context; a caller who brings no identity, or an identity the
    verifier does not accept, is refused as "not allowed" (exit 4), never
    guessed into a default. ``verb`` names the commanding surface in the
    refusal.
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
        message = f"you may not use {verb} here"
        raise cli_shell.not_allowed(
            message,
            why=str(error),
            next_step="on the hub, run this as the operator",
        ) from error


def _session_caller_scope(args: argparse.Namespace) -> PrincipalContext:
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


def _read_note() -> str:
    """When the view read the log, with the zone named once (CLI-R16, CLI-R17)."""
    now = datetime.now().astimezone()
    return f", read {cli_view.clock(now)} {cli_view.zone_name(now)}".rstrip()


def _fitted_lines(lines: list[str], *, width: int | None = None, wrap: bool = True) -> list[str]:
    """Every line of a view made to fit the view's width (CLI-R14).

    A line that fits is kept as it is. A longer one wraps at its last space
    that fits, its continuation two columns in, so nothing is lost to a
    narrow terminal. ``wrap=False`` cuts instead, for the live stream: there
    one line is redrawn in place, so it must stay one line.
    """
    limit = cli_view.view_width() if width is None else width
    ascii_marks = cli_view.ascii_marks()
    fitted: list[str] = []
    for line in lines:
        if cli_view.display_width(line) <= limit:
            fitted.append(line)
        elif wrap:
            fitted.extend(cli_view.wrap(line, limit, indent=2))
        else:
            fitted.append(cli_view.cut(line, limit, ascii_marks=ascii_marks))
    return fitted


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
        time = cli_view.clock_seconds(at) if at else "??:??:??"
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

    ``repo`` is either a GitHub ``owner/name`` or ``local:<directory>`` for
    the file-based board adapter (issue #335 AC4): a local board lets a
    developer exercise the selection and the loop end-to-end without a live
    board or GitHub token, which is what the synthetic-board acceptance case
    A87 demands. A PR for the same branch counts as already in flight, so
    the loop does not start a second delivery for it.
    """
    if repo.startswith("local:"):
        return _fetch_local_issues(repo.removeprefix("local:"))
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
            "number,title,labels,body",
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
    open_numbers = {str(issue["number"]) for issue in issues}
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
        body = str(issue.get("body") or "")
        # A "Blocked by" reference counts only while the referenced issue is
        # itself still open: a dependency that has been delivered must not
        # keep its dependents waiting. The open set is the very board we just
        # read, so this resolution costs no extra calls.
        blocked_by = frozenset(n for n in parse_blocked_by(body) if n in open_numbers)
        result.append(
            BoardIssue(
                external_id=number,
                title=str(issue["title"]),
                labels=labels,
                has_open_pr=bool(prs.stdout.strip()),
                body=body,
                blocked_by=blocked_by,
            )
        )
    return result


def _fetch_local_issues(directory: str) -> list[BoardIssue]:
    """Open issues from the file-based local board adapter (issue #335 AC4).

    Reads every issue file the ``LocalBoard`` stores (one JSON file per
    issue, skip the ``Done`` ones), in the same shape the GitHub path
    produces: labels, body, open PR and resolved dependencies. A local
    board has no PR state, so ``has_open_pr`` stays false and a blocked_by
    reference counts only while the referenced issue is also on the board —
    matching the open-set resolution of the GitHub path.
    """
    board = LocalBoardAdapter(board=_local_board(directory))
    open_issues = board.fetch_changes()
    open_numbers = {str(issue["external_id"]) for issue in open_issues}
    result: list[BoardIssue] = []
    for raw in open_issues:
        external_id = str(raw["external_id"])
        raw_labels = raw.get("labels")
        labels_values = raw_labels if isinstance(raw_labels, list) else []
        labels = frozenset(str(label) for label in labels_values)
        body = str(raw.get("body") or "")
        result.append(
            BoardIssue(
                external_id=external_id,
                title=str(raw.get("title") or external_id),
                labels=labels,
                body=body,
                blocked_by=frozenset(n for n in parse_blocked_by(body) if n in open_numbers),
            )
        )
    return result


def _local_board(directory: str) -> LocalBoard:
    """The LocalBoard store over a directory, created when missing."""
    return LocalBoard(directory)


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
            # A model nobody recorded is unknown, never a word like
            # "default" that reads as a real choice (LOG-R6, DEL-R41).
            "model": str(start.get("model") or "unknown"),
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


def _project_settings() -> dict[str, object]:
    """The ``[project]`` table of the project settings, or empty.

    DEL-E16 fixes ``~/.config/dev-org/config.toml`` as the place, with
    ``engine`` and ``model`` required and ``node`` meaning ``local`` when
    absent. A missing or unreadable file yields nothing, and the caller
    decides whether that is a refusal (a delivery needs a model) or
    acceptable (an observation that has nothing to show).
    """
    try:
        with PROJECT_SETTINGS_FILE.open("rb") as handle:
            data = tomllib.load(handle)
    except OSError, tomllib.TOMLDecodeError:
        return {}
    project = data.get("project")
    return dict(project) if isinstance(project, dict) else {}


def _engine_model() -> str | None:
    """The model the project settings name, or None (DEL-R41).

    The ``[project] model`` line is the model every attempt runs with.
    There is deliberately no fallback to the engine's own default: a
    delivery with no model is refused before a session starts, because a
    silent fallback hides which model spent the money and which one failed.
    """
    model = _project_settings().get("model")
    if isinstance(model, str) and model.strip():
        return model.strip()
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


def _remote_dispatch_enabled() -> bool:
    """Whether the operator has switched remote dispatch on (issue #292).

    Off by default: a run on a rented node costs money, so it needs an
    explicit ``DEVORG_REMOTE_DISPATCH=on`` in the environment of the command.
    """
    return os.environ.get(REMOTE_DISPATCH_SWITCH, "") == "on"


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


def _run_delivery(args: argparse.Namespace, *, external_id: str) -> int:  # noqa: C901, PLR0911, PLR0915 - the entry owns every refusal before the run
    """Shared delivery setup and run; the exit code."""
    # The delivery/merge/publish surface is the operator's hub mandate (issue
    # #211): a session or node context that attempts it is refused before any
    # writing starts, with the mandate reason naming the command and profile.
    _gate_privileged("deliver")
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
    # The model is the operator's --model for this one run, else the project
    # settings' [project] model. There is no third source: the engine's own
    # default never runs a delivery (DEL-R41, OD-BOARD-5). --model changes
    # nothing on disk, so the settings keep their model for the next run.
    chosen_model = explicit_model or _engine_model()
    try:
        _validate_dispatch(node_id or "local", chosen_model)
    except DeliveryError as error:
        print(f"dev-org {_verb(args)}: {error}")  # noqa: T201
        return 1
    if not chosen_model:
        number = external_id.removeprefix("GH-")
        print(f"error: {external_id} was not delivered: no model is named")  # noqa: T201
        print(f"  why:  [project] model is missing from {PROJECT_SETTINGS_FILE}")  # noqa: T201
        print(f"  next: add it there, or run dev-org deliver {number} --model <model>")  # noqa: T201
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
    # The model resolved above is the one the session gets: it is handed to
    # the adapter as the engine's own session setting, so the engine never
    # falls back to a model of its own (DEL-R41, issue #151).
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
        dispatched = _dispatched_engine(args, delegate=engine, node_id=node_id)
        if dispatched is None:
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
        # The model that actually runs, never a word like "default": the
        # started line must name the model of the settings or --model
        # (DEL-R41, LOG-R6).
        "model": chosen_model,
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
        cause = str(error)
        if cause.lower().startswith("model unknown"):
            # CLI-R7: what is wrong, the cause, and one step. The model is
            # the one thing the operator can change for the next run.
            number = external_id.removeprefix("GH-")
            print(f"error: {external_id} was not delivered")  # noqa: T201
            print(f"  why:  {cause}")  # noqa: T201
            print(f"  next: dev-org deliver {number} --model <a model the provider knows>")  # noqa: T201
        else:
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


__all__ = [
    "DEFAULT_HUB_DSN",
    "BoardIssue",
    "BoardLoop",
    "DeliveryError",
    "EntryService",
    "InMemoryStore",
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
    "eligible",
    "hub_credentialed",
    "opencode_session_store",
    "psycopg",
    "transcript_supported",
]
