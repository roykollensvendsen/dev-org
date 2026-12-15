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
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import tomllib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, NoReturn

import psycopg

from dev_org import cli_shell, cli_view
from dev_org.agents.acp_adapter import OWNER_ENV, OpenCodeApcAdapter
from dev_org.agents.claude_code import ClaudeCodeAdapter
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
from dev_org.core import keep
from dev_org.core import loop_lock as _loop_lock
from dev_org.core import split as _split
from dev_org.core.board import (
    BoardIssue,
    dependency_states,
    eligible,
    issues_held_by_open_prs,
    pick,
    slice_reasons,
    wait_reasons,
)
from dev_org.core.board_loop import BoardLoop, CheckoutStaleError, CheckoutStatus
from dev_org.core.board_states import BoardKeeper, IssueFacts
from dev_org.core.board_states import stamp as board_stamp
from dev_org.core.comm import SessionComms, UnknownRoleError
from dev_org.core.delivery import (
    DeliveryError,
    DeliveryRefusedError,
    DeliveryRunner,
    EngineAdapter,
    branch_for_pick,
    clean_scratch,
    default_workspace,
    default_worktrees_root,
    delivery_branch,
    delivery_identity,
    ensure_delivery_workspace,
    is_delivery_branch,
    last_check_time_from,
    live_engine_session_from_trace,
    make_policy,
    scratch_pause_reason,
)
from dev_org.core.escalation import (
    EscalationPolicy,
    EscalationProbe,
    EscalationState,
    Escalator,
    loop_down_case,
    no_merge_case,
    repeated_failure_case,
    standing_alarm_case,
)
from dev_org.core.labels import ensure as ensure_labels
from dev_org.core.limits import Limits, LimitsError
from dev_org.core.limits import parse_limits as limits_parse_limits
from dev_org.core.log import (
    DeliveryWork,
    FileLogStore,
    LogError,
    LogRecord,
    delivery_work_line,
    make_record,
    measure_delivery_work,
)
from dev_org.core.merge import MergeService, MergeStateStore, make_merge_policy
from dev_org.core.message_channel import MessageChannel
from dev_org.core.protected_paths import protected_classes_for
from dev_org.core.queue_insight import QueueInsight
from dev_org.core.reconcile import ReconcileOperation, Reconciler
from dev_org.core.session_registry import SessionRegistry
from dev_org.core.slice_parser import parse_issue
from dev_org.core.tmux_sessions import DEVORG_TMUX_SERVER, TmuxSessions
from dev_org.core.work_view import WorkView
from dev_org.core.work_view import _describe as _describe_payload
from dev_org.gateway.board_dir import BOARD_DIR_ENV, BoardDirAdapter, BoardDirError
from dev_org.gateway.clock import Clock
from dev_org.gateway.engine_script import SCRIPT_ENV, ScriptedEngine, ScriptError
from dev_org.gateway.github import GitHubAdapter
from dev_org.gateway.github_dir import GITHUB_DIR_ENV, GitHubDirAdapter, GitHubDirError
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
from dev_org.providers.trajrl import PinnedProgram
from dev_org.reconcilers import (
    BranchWithoutPrReconciler,
    EngineWithoutOwnerReconciler,
    StaleStopMarkerReconciler,
    StoreLockReconciler,
    WorktreeWithoutDeliveryReconciler,
)
from dev_org.state import PostgresOperationJournal, forms, generations
from dev_org.state.models import Attempt, Event, Task
from dev_org.state.pg_store import PostgresStore
from dev_org.state.store import InMemoryStore

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from dev_org.identity import PrincipalContext
    from dev_org.policy.engine import PolicyEngine
    from dev_org.providers.trajrl import PinnedProgram
    from dev_org.state.store import Store


#: The local check a delivery runs before it opens its pull request. It
#: installs every optional extra, as continuous integration does, because this
#: module imports the database driver, which is an extra: without it dev-org
#: cannot start in a fresh delivery folder, the check fails, and good work is
#: closed as unfinished.
DELIVERY_VERIFY_COMMAND = "uv run --all-extras dev-org check"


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

#: dev-org's own config, where the GitHub App id and the repo live. It is the
#: one config folder of DEL-R28 (``forms.config_dir``), so ``XDG_CONFIG_HOME``
#: and ``DEVORG_CONFIG_DIR`` move it in a subprocess exactly as they move
#: everything else (#647): a delivery attempt's checks and engine resolve it
#: to the attempt's own sandbox, never the operator's folder.
CONFIG_DIR = forms.config_dir()
KEYS_FILE = CONFIG_DIR / "keys.env"
PEM_FILE = CONFIG_DIR / "dev-org-app.pem"
#: The project settings (DEL-E16): ``[project]`` names the engine, model and
#: node every attempt runs with. The model there is the one a delivery uses;
#: there is no fallback to the engine's own default (DEL-R41).
PROJECT_SETTINGS_FILE = CONFIG_DIR / "config.toml"

#: The operator's delivery pin (t-GH-852): the commit of dev-org's *own* code
#: the deliveries run, beside the newest ``main``. It is the known-good version
#: a merge must prove itself against before the rig adopts it (ADR-DEV-034).
#: It lives in the operator's settings folder as its own small file (a bare SHA,
#: one line), so writing the pin never risks a torn ``config.toml`` and the
#: night watch can read and write it from bash as easily as the loop reads it
#: from Python. An absent or empty file means "no pin": the running checkout's
#: own HEAD is the version (the behaviour before this change).
PIN_FILE = CONFIG_DIR / "pin"

#: The loop-wide graceful-stop marker: `dev-org interrupt` writes it, and a
#: running `dev-org work --loop` polls it at each cycle boundary so a separate
#: process can ask the loop to stop between cycles (issue #225). The marker
#: lives in the shared state folder of DEL-R28, not the config folder: a stop
#: requested by any generation is seen by the loop of another, so each can stop
#: the other's loop (GEN-R37).
STOP_MARKER = forms.loop_stop_path()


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


#: The one project the log store records are written for. The log page shows
#: one project (OD-LOG-6); dev-org delivers on its own repository.
_LOGGED_PROJECT = "roykollensvendsen/dev-org"

#: How a followed event becomes a log event: the catalogue name. Progress
#: rows (``task.progress``) have no log line (LOG-R16), and an event with no
#: entry here is left to the trace and the durable store, not the log page.
#: The per-look ``loop.skipped`` bookkeeping of every waiting issue is left
#: out too: the log page names silence in one ``idle`` line, not one refused
#: line per waiting issue each look (LOG-R7).
_LOG_EVENT_MAP: dict[str, str] = {
    "loop.picked": "delivery.picked",
    "loop.failed": "delivery.finished",
    "delivery.ended": "delivery.finished",
    "pr.opened": "pr.opened",
    "pr.checks": "pr.checks",
    "pr.merged": "pr.merged",
    "branch.pushed": "branch.pushed",
    "session.usage": "session.usage",
}

#: A finished reason the trace gives that is also a catalogue code; anything
#: else falls back, so a translated ``delivery.finished`` stays readable.
_FINISHED_REASONS = {
    "no_change",
    "engine_died",
    "local_checks_failed",
    "pr_checks_failed",
    "conflict",
    "out_of_time",
}


def _issue_from_task(task_id: str) -> int | None:
    """The issue number a ``t-GH-<n>`` task id names, or None."""
    match = re.match(r"^t-GH-(\d+)$", task_id.strip())
    return int(match[1]) if match else None


def _record_moment(value: object) -> datetime | None:
    """One trace record's ``occurred_at`` as a datetime, or None."""
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except TypeError, ValueError:
        return None


def _log_record_for(record: dict[str, object]) -> LogRecord | None:  # noqa: C901, PLR0911, PLR0912 - one branch per catalogue event
    """One followed event as the log page's catalogue event, or None to leave out.

    The loop and the deliveries journal in the follow vocabulary; the log page
    reads its own closed catalogue (LOG-R3). This translates one followed
    event into that catalogue's shape, filling only what the event carried and
    leaving the fields it did not learn as null, never guessed (LOG-R6). An
    event with no catalogue equivalent (a progress row, a lookalike dev-org
    bookkeeping event) is left out: the log gives a step no line for its
    progress (LOG-R16), and these events stay in the trace and the durable
    store that other readers use. ``None`` leaves the event out.
    """
    event_type = str(record.get("event_type") or "")
    target = _LOG_EVENT_MAP.get(event_type)
    if target is None or event_type == "task.progress":
        return None
    raw_payload = record.get("payload")
    payload: dict[str, object] = raw_payload if isinstance(raw_payload, dict) else {}
    issue = _issue_from_task(str(record.get("task_id") or ""))
    at = _record_moment(record.get("occurred_at"))
    if target == "delivery.picked":
        title = payload.get("title")
        if not isinstance(title, str):
            title = str(record.get("title") or "")
        priority = payload.get("priority")
        if not isinstance(priority, int):
            priority = 0
        return make_record(
            "delivery.picked",
            _LOGGED_PROJECT,
            {"title": title, "priority": priority, "reason": "highest_priority"},
            issue=issue,
            occurred_at=at,
            text=title,
            details=(f"why: priority {priority}, ready, depends on nothing open",),
        )
    if target == "delivery.finished" and event_type == "delivery.ended":
        # The delivery's own one ``delivery.ended`` line (t-GH-851): every way a
        # delivery ended is journaled here in plain words, carrying the step, the
        # reason, the attempt and the PR (or that none was opened). The log page
        # draws it as one ``delivery.finished`` line naming the reason and, when
        # there is a pull request, that PR — so the watch shows that the delivery
        # gave up and, when it got further, what it left.
        reason = payload.get("reason")
        if not isinstance(reason, str) or not reason:
            reason = "delivery ended"
        pr = payload.get("pr")
        step = payload.get("step")
        attempt = payload.get("attempt")
        details: list[str] = []
        if isinstance(pr, int):
            details.append(f"pull request #{pr}")
        if isinstance(step, str) and step:
            details.append(f"stopped at {step}")
        return make_record(
            "delivery.finished",
            _LOGGED_PROJECT,
            {
                "outcome": "done" if payload.get("pr_opened") is True or pr is not None else "failed",
                "reason": reason,
                "duration_s": None,
                "used": {"engine_s": None, "tokens": None, "money": None},
                "kept": None,
                "next": None,
            },
            issue=issue,
            attempt=int(attempt) if isinstance(attempt, int) else None,
            occurred_at=at,
            details=tuple(details),
            claimed=("used",),
        )
    if target == "delivery.finished":
        reason = payload.get("reason")
        if not isinstance(reason, str) or reason not in _FINISHED_REASONS:
            reason = "no_change"
        return make_record(
            "delivery.finished",
            _LOGGED_PROJECT,
            {
                "outcome": "failed",
                "reason": reason,
                "duration_s": None,
                "used": {"engine_s": None, "tokens": None, "money": None},
                "kept": None,
                "next": None,
            },
            issue=issue,
            occurred_at=at,
            claimed=("used",),
        )
    if target == "pr.opened":
        pr = payload.get("pr")
        if not isinstance(pr, int):
            return None
        return make_record(
            "pr.opened",
            _LOGGED_PROJECT,
            {"pr": pr, "url": payload.get("url"), "draft": None, "labels": []},
            issue=issue,
            occurred_at=at,
        )
    if target == "pr.checks":
        pr = payload.get("pr")
        outcome = payload.get("outcome")
        if not isinstance(pr, int) or not isinstance(outcome, str):
            return None
        return make_record(
            "pr.checks",
            _LOGGED_PROJECT,
            {
                "pr": pr,
                "outcome": outcome,
                "passed": payload.get("passed"),
                "total": payload.get("total"),
                "duration_s": None,
                "failed": [],
                "commit": None,
            },
            issue=issue,
            occurred_at=at,
        )
    if target == "pr.merged":
        pr = payload.get("pr")
        # The loop's own merge pass hands the number as text, the delivery as
        # an integer; both are kept as a number when numeric, never guessed.
        if isinstance(pr, str):
            number = pr.removeprefix("GH-").removeprefix("#")
            pr = int(number) if number.isdigit() else pr
        commit = payload.get("merge_commit")
        if not isinstance(pr, int) or not isinstance(commit, str):
            return None
        return make_record(
            "pr.merged",
            _LOGGED_PROJECT,
            {"pr": pr, "merge_commit": commit, "by": "dev-org", "rule": "green_complete_unprotected"},
            issue=issue,
            occurred_at=at,
        )
    if target == "branch.pushed":
        branch = payload.get("branch")
        if not isinstance(branch, str):
            return None
        return make_record(
            "branch.pushed",
            _LOGGED_PROJECT,
            {"branch": branch, "commit": None, "rebased_at": None},
            issue=issue,
            occurred_at=at,
        )
    if target == "session.usage":
        return make_record(
            "session.usage",
            _LOGGED_PROJECT,
            {
                "model": payload.get("model"),
                "provider": payload.get("provider"),
                "tokens_in": payload.get("tokens_in"),
                "tokens_out": payload.get("tokens_out"),
                "tokens_per_s": payload.get("tokens_per_s"),
                "latency_ms": payload.get("latency_ms"),
                "request_id": payload.get("request_id"),
            },
            issue=issue,
            occurred_at=at,
        )
    return None


def _log_store_writer() -> Callable[[dict[str, object]], None]:
    """A best-effort writer that appends followed events to the log store.

    This is how `dev-org log` comes to show the live work (t-GH-726): the loop
    and the deliveries journal in the follow vocabulary, and this writer
    translates each into the log page's catalogue event and stores it, so the
    ``log`` command reads the same events as ``follow``. A record that has no
    catalogue equivalent (a progress row) or that the catalogue refuses is
    dropped silently, exactly as a failed trace or durable write never fails
    the loop or the delivery (A28).
    """
    store = log_store()

    def writer(record: dict[str, object]) -> None:
        try:
            translated = _log_record_for(record)
        except LogError:
            return
        if translated is None:
            return
        try:
            store.append(translated)
        except LogError:
            return

    return writer


def _loop_event_sink(
    durable: Callable[[dict[str, object]], None] | None = None,
) -> Callable[[str, dict[str, object]], None]:
    """An audit sink for BoardLoop events: append each to the durable log.

    Loop choices and results are events (A28); appending them to the durable
    store (the authoritative sink) and the same ``follow.jsonl`` trace that
    ``dev-org follow`` reads keeps the loop's work observable with the
    deliveries (t-GH-619). ``durable`` is an optional already-built durable
    appender; when omitted the sink builds its own best-effort one. The sink is
    best-effort: a trace or durable write failure never fails the loop.
    """
    trace = CONFIG_DIR / "follow.jsonl"
    durable = _durable_event_sink() if durable is None else durable
    log = _log_store_writer()

    def sink(event_type: str, payload: dict[str, object]) -> None:
        # The same task id the delivery runner builds (t-GH-<number>), so the
        # loop's events merge with the engine's into one work-view row instead
        # of a duplicate (#94 vs t-GH-94).
        number = str(payload.get("external_id") or "")
        task_id = f"t-GH-{number}" if number else ""
        record: dict[str, object] = {
            "event_type": event_type,
            "task_id": task_id,
            "title": str(payload.get("title") or ""),
            "source": "dev-org-loop",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": payload,
        }
        try:
            with trace.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")
        except OSError:
            return
        # The same event reaches the log store `dev-org log` reads, so the log
        # page shows the loop's live work (t-GH-726); best-effort.
        log(record)
        if durable is not None:
            try:
                durable(record)
            except Exception:  # noqa: BLE001 - a durable-log write never fails the loop
                return

    return sink


def _loop_merge_pass(repo: str) -> Callable[[], str]:
    """The loop's own merge pass, wired to run one at-a-time merge per cycle.

    t-GH-462: the loop runs its own merge step each round instead of a
    separate night-watch process. Returns a callable that runs one
    ``MergeService.run_once`` pass — the same gate machinery as the
    ``dev-org merge`` command (#387) — against the live repository, and
    returns a one-line human reason for what it did (or did not) merge. The
    pass merges at most one PR per round, rebases a BEHIND candidate before
    arming, and never arms a protected-class, needs:human, or person's PR:
    the guards from ``core/merge.py`` are exactly the ones used here.

    The loop has already passed its shadow/canary period (issue 462 is its
    deploy), so this service runs armed, not in shadow. Wiring the concrete
    adapter is this seam's job (ADR-DEV-012); the ``BoardLoop`` only knows
    the callable it is handed.
    """

    def _pass() -> str:
        app_id = _read_key("GITHUB_APP_ID")
        if not app_id or not PEM_FILE.exists():
            return "merge skipped: the GitHub App id or key is missing"
        adapter = GitHubAdapter(app_id=int(app_id), private_key_path=PEM_FILE, repo=repo)
        gateway = GatewayService(
            board=adapter,
            git=adapter,
            merge=adapter,
            policy=make_merge_policy(),
            ownership=lambda: True,
        )
        service = MergeService(gateway=gateway, store=MergeStateStore(), on_event=_merge_event_sink())
        try:
            snapshots = _loop_merge_snapshots(adapter)
        except Exception as error:  # noqa: BLE001 - a read failure must not arm anything or stop the loop
            return f"merge skipped: the pull requests cannot be read: {error}"
        decision = service.run_once(snapshots)
        return decision.reason

    return _pass


def _loop_merge_snapshots(adapter: GitHubAdapter) -> list[dict[str, object]]:
    """Read the open PRs and shape them with the merge gates' facts.

    Mirrors the ``dev-org merge`` command's snapshot builder, so the loop
    sees exactly the gates ``core/merge.py`` decides on: risk, reviews, the
    protected class, required checks, and strict up-to-date. A protected PR
    is never handed to the arming gate as armable — its ``protected`` fact is
    set from the changed paths (DEL-R22).
    """
    protection = adapter.branch_protection()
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
        # ``**raw`` carries the labels into the merge decision's mapping so
        # its own label gates (risk fallback, needs:human) see them; this
        # snapshot only adds the enriched review and protection facts.
        review_present = False
        approvals = 0
        blocking = 0
        for review in reviews:
            state = str(review.get("state") or "").upper()
            if state in {"APPROVED", "CHANGES_REQUESTED", "COMMENTED", "DISMISSED"}:
                review_present = True
            if state == "APPROVED":
                approvals += 1
            if state == "CHANGES_REQUESTED" or bool(review.get("blocking")):
                blocking += 1
        protected_classes = protected_classes_for(paths)
        snapshots.append(
            {
                **raw,
                "protected": bool(protected_classes),
                "protected_class": protected_classes[0] if protected_classes else None,
                "review_present": review_present,
                "approvals": approvals,
                "blocking_findings": blocking,
                "required_checks": bool(protection.get("required_checks")),
                "strict_up_to_date": bool(protection.get("strict")),
            }
        )
    return snapshots


def _merge_event_sink() -> Callable[[str, dict[str, object]], None]:
    """Append merge decisions to the same trace ``dev-org follow`` reads.

    The loop's own merge pass (t-GH-462) journals its decisions through this
    sink. Each record is written to the ``follow.jsonl`` trace and, like the
    loop's own events, forwarded to the log store ``dev-org log`` reads, so
    the log page says what the merge pass did (t-GH-726). Best-effort: a
    trace or log write failure never fails the merge.
    """
    trace = CONFIG_DIR / "follow.jsonl"
    log = _log_store_writer()

    def sink(event_type: str, payload: dict[str, object]) -> None:
        record: dict[str, object] = {
            "event_type": event_type,
            "task_id": "",
            "source": "dev-org-merge",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": payload,
        }
        try:
            trace.parent.mkdir(parents=True, exist_ok=True)
            with trace.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")
        except OSError:
            return
        # The same decision reaches the log store `dev-org log` reads
        # (t-GH-726); best-effort, like every observation write.
        log(record)

    return sink


def _loop_blockage_check(repo: str) -> Callable[[], bool]:
    """The loop's own blockage check: writes the operator's BLOCKED notice.

    t-GH-462: the loop detects a grind itself — an aborted delivery, a full
    disk, a run of failed deliveries — each round instead of relying on the
    night watch. Runs the same ``scripts/night-blockage.sh`` the watch and
    the 30-minute health cron use, so the detection and the operator's
    message cannot drift. Returns whether a blockage is now active (the
    script's exit code: 0 = clear, 1 = BLOCKED written). Best-effort: a
    failure to run the check is reported as ``no blockage`` rather than
    stopping the loop.
    """
    del repo  # the blockage script reads the rig, not this repository's name
    scripts = _repo_scripts()
    script = scripts / "night-blockage.sh" if scripts else None

    def _check() -> bool:
        if script is None or not script.exists():
            return False
        bash = shutil.which("bash")
        if bash is None:
            return False
        try:
            result = subprocess.run(  # noqa: S603 - our own literal script path and arguments
                [bash, str(script)],
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
        except Exception:  # noqa: BLE001 - a failed check is not a blockage to act on
            return False
        return result.returncode != 0

    return _check


def _loop_propose_splits(repo: str) -> Callable[[], str]:
    """The loop's own split-proposal step: flag large deliveries, ask for a split.

    t-GH-755: each round, before a pick, dev-org asks for a split on its
    own. An open delivery that breaks a count of BOARD-R5 (more than three
    criteria, more than eight expected files, or a title over 60 characters)
    is too much for one slice, so dev-org adds ``needs:split`` once and
    writes the ``split`` note, and the selector then starts no delivery of
    it until the operator answers (wait_reasons gates on ``needs:split``).
    Writes nothing when no issue is too large. The proposal producer (a
    session) is the caller's other seams' job; without one the note says
    ``No split is proposed.`` and asks the operator to split by hand
    (BOARD-R29). Best-effort: a missing App credential disables the step and
    returns a one-line reason, and a raise from one issue never stops the
    loop (the loop journals ``loop.split_proposal_failed``). The concrete
    adapter is this seam's job (ADR-DEV-012); the ``BoardLoop`` only knows
    the callable it is handed.
    """

    def _pass() -> str:
        app_id = _read_key("GITHUB_APP_ID")
        if not app_id or not PEM_FILE.exists():
            return "split proposal skipped: the GitHub App id or key is missing"
        adapter = GitHubAdapter(app_id=int(app_id), private_key_path=PEM_FILE, repo=repo)
        try:
            issues = _fetch_open_issues(repo)
        except Exception as error:  # noqa: BLE001 - an unreadable board must not stop the loop
            return f"split proposal skipped: the board cannot be read: {error}"
        flags = _split.flag_split_needs(adapter, issues)
        if not flags:
            return "no issue needs a split"
        return "; ".join(f"#{flag.external_id} {flag.status}" for flag in flags)

    return _pass


def _loop_flag_unfinished(repo: str) -> Callable[[], str]:
    """The loop's own evidence-based split step: ask after two unfinished ends.

    t-GH-909: each round, before a pick, dev-org reads its own trace for how
    each open delivery has ended. An issue whose last two deliveries both
    ended unfinished -- the work still in a draft -- gets ``needs:split``,
    its ready label taken off, and one ``split`` note, so the loop does not
    pick it a third time. The evidence the note names is how many attempts
    ended unfinished and, when the trace saw it, which criteria were still
    unmet and which of those only the owner can carry out (a second machine,
    the owner's hands). Best-effort, like the size-based split step: a
    missing App credential or an unreadable trace disables the step and
    returns a one-line reason, and the loop journals a raise without
    stopping. ``endings`` are built here from the trace; the core knows only
    the ending records it is handed (ADR-DEV-012).
    """

    def _pass() -> str:
        app_id = _read_key("GITHUB_APP_ID")
        if not app_id or not PEM_FILE.exists():
            return "evidence split skipped: the GitHub App id or key is missing"
        adapter = GitHubAdapter(app_id=int(app_id), private_key_path=PEM_FILE, repo=repo)
        try:
            issues = _fetch_open_issues(repo)
        except Exception as error:  # noqa: BLE001 - an unreadable board must not stop the loop
            return f"evidence split skipped: the board cannot be read: {error}"
        endings = _delivery_ending_evidence()
        flags = _split.flag_split_on_evidence(adapter, issues, endings=endings)
        if not flags:
            return "no issue ended unfinished twice"
        return "; ".join(f"#{flag.external_id} {flag.status}" for flag in flags)

    return _pass


def _delivery_ending_evidence() -> dict[str, list[_split.AttemptEnding]]:
    """How each issue's deliveries ended, read from dev-org's own trace.

    Reads every ``delivery.ended`` record (the one event every way a delivery
    can end reaches) and, newest last, builds one :class:`AttemptEnding` per
    issue. An ending is unfinished -- ``finished`` False -- when the record's
    delivery left the work in a draft (the attempt ran out of time); the trace
    may also name the criteria still unmet and those only the owner can reach,
    which the split note then repeats. An ending is finished when it opened a
    ready pull request; one that failed before any pull request is neither and
    is skipped. A record that cannot be read means no ending.
    """
    records = _read_trace_records(CONFIG_DIR / "follow.jsonl")
    endings: dict[str, list[_split.AttemptEnding]] = {}
    for record in records:
        if record.get("event_type") != "delivery.ended":
            continue
        external_id = str(record.get("external_id") or "")
        if not external_id.isdigit():
            continue
        payload = record.get("payload")
        payload_mapping = payload if isinstance(payload, dict) else {}
        unfinished = bool(payload_mapping.get("draft")) or bool(payload_mapping.get("partial"))
        finished = bool(payload_mapping.get("pr_opened")) and not unfinished
        if not unfinished and not finished:
            # A failure before any pull request says nothing about size.
            continue
        unmet = _list_of_ints(payload_mapping.get("unmet"))
        owner_run = _list_of_ints(payload_mapping.get("owner_run"))
        endings.setdefault(external_id, []).append(
            _split.AttemptEnding(finished=finished, unmet=unmet, owner_run=owner_run)
        )
    return endings


def _list_of_ints(value: object) -> tuple[int, ...]:
    """A JSON list of ints; anything else reads as empty."""
    if not isinstance(value, list):
        return ()
    return tuple(int(item) for item in value if isinstance(item, int))


def _escalation_state_path() -> pathlib.Path:
    """The durable escalation-state file, moved like the merge state by CONFIG_DIR."""
    return CONFIG_DIR / "escalation-state.json"


class _EscalationJsonStore:
    """A durable JSON store for the escalation state (one session at a time).

    Mirrors ``MergeStateStore``: a missing file is the safe default, a corrupt
    or unreadable file fails closed (no active session, no spend from today is
    known), so a broken store cannot start or refund a session.
    """

    def __init__(self, path: pathlib.Path | None = None) -> None:
        self.path = path or _escalation_state_path()

    def load(self) -> EscalationState:
        """Today's state, or the default when the file is missing or corrupt."""
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return EscalationState()
        except OSError:
            return EscalationState()
        try:
            data = json.loads(text)
        except ValueError:
            return EscalationState()
        return EscalationState.from_dict(data)

    def save(self, state: EscalationState) -> None:
        """Write the state atomically, as the merge store does."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(state.to_dict()) + "\n", encoding="utf-8")
        temporary.replace(self.path)


def _escalation_policy() -> EscalationPolicy:
    """The DEL-R59 bounds: a time budget and a daily cap.

    The operator can tune them through ``DEVORG_ESCALATION_*`` variables the
    same way the other rig settings are tuned; the defaults are the standing
    DEL-R59 choices: a bounded session and a small daily spend on the owner's
    subscription.
    """
    return EscalationPolicy(
        session_time_s=_env_int("DEVORG_ESCALATION_TIME_S", 45 * 60),
        sessions_per_day=_env_int("DEVORG_ESCALATION_PER_DAY", 2),
    )


def _env_int(name: str, default: int) -> int:
    """One bound the operator set, or the default when unset or unreadable."""
    raw = os.environ.get(name, "")
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(1, value)


def _escalation_start_session(mandate: str) -> object:
    """Open one stuck-repair session on the owner's Claude subscription.

    This is the composition seam DEL-R59 names: the escalation policy decided
    a session may start, and this callable opens it with the mandate the core
    built. In this delivery it journals the start on the trace (so the stuck
    repair is observable even before a live session is wired); a later
    delivery drives the Claude Code adapter with the mandate in dev-org's own
    working copy. Best-effort: a journal failure never fails the loop.
    """
    trace = CONFIG_DIR / "follow.jsonl"
    record = {
        "event_type": "escalation.started",
        "task_id": "",
        "title": "stuck-repair",
        "source": "dev-org-loop",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"mandate": mandate},
    }
    try:
        with trace.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
    except OSError:
        return None
    return None


def _loop_escalate(repo: str) -> Callable[[], str]:
    """The loop's own stuck-detection step (DEL-R59, t-GH-729).

    Each cycle this reads dev-org's own log and the health facts and lets the
    escalation policy decide whether a stuck-repair session may start now.
    One session runs at a time, within a daily cap and a time budget; a spent
    subscription budget is reported, not retried. What the session needs from
    a person reaches the operator as one notice naming the action. The step
    is best-effort and anonymous to the loop (ADR-DEV-012): a fact that
    cannot be read means that case is not stuck, so the loop never stops.
    """
    del repo  # the trace and the config drive the read, not the repository's name

    def _step() -> str:
        probe = _escalation_probe()
        store = _EscalationJsonStore()
        budget = _claude_code_budget()
        escalator = Escalator(
            start=_escalation_start_session,
            store=store,
            policy=_escalation_policy(),
            usage_ok=lambda: budget is None or budget > 0,
            now=lambda: datetime.now(UTC),
        )
        return escalator.decide(probe).outcome

    return _step


def _escalation_probe() -> EscalationProbe:
    """The caller's answer to "is dev-org stuck now?", from dev-org's own log.

    Reads the trace and the health facts and picks the highest-priority
    DEL-R59 case that holds (no merge, a repeated failure, the loop down, a
    standing alarm). A fact that cannot be read means that case is not stuck,
    so the loop never acts on a guess.
    """
    records = _read_trace_records(CONFIG_DIR / "follow.jsonl")
    now = datetime.now(UTC)
    case = repeated_failure_case(records, now=now, attempts=3)
    if case is not None:
        log_lines = _recent_log_lines(records, limit=8)
        return EscalationProbe(case=case, log_lines=log_lines)
    case = no_merge_case(
        records,
        now=now,
        bound_s=_env_int("DEVORG_ESCALATION_MERGE_SILENT_S", 3 * 60 * 60),
        has_mergeable_work=_escalation_has_mergeable(),
    )
    if case is not None:
        log_lines = _recent_log_lines(records, limit=8)
        return EscalationProbe(case=case, log_lines=log_lines)
    case = loop_down_case(
        loop_is_running=_escalation_loop_running(),
        restart_was_tried=_escalation_restart_tried(records, now),
    )
    if case is not None:
        log_lines = _recent_log_lines(records, limit=8)
        return EscalationProbe(case=case, log_lines=log_lines)
    case = standing_alarm_case(
        alarm_standing_s=_escalation_alarm_age(),
        bound_s=_env_int("DEVORG_ESCALATION_ALARM_S", 6 * 60 * 60),
    )
    if case is not None:
        log_lines = _recent_log_lines(records, limit=8)
        return EscalationProbe(case=case, log_lines=log_lines)
    return EscalationProbe(case=None)


def _recent_log_lines(records: list[dict[str, object]], *, limit: int) -> tuple[str, ...]:
    """The newest ``limit`` trace lines, oldest first, for the mandate's evidence."""
    rows: list[str] = []
    for record in records:
        if not isinstance(record.get("event_type"), str):
            continue
        rows.append(f"{record.get('occurred_at', '')} {record.get('event_type')} {record.get('task_id', '')}")
    return tuple(rows[-limit:])


def _escalation_has_mergeable() -> bool:
    """Whether an open, mergeable pull request is waiting.

    Reads the open pull requests through the same GitHub App the merge pass
    uses; when the credential or the board is absent, it is ``False`` so the
    no-merge case is not raised on a guess. Best-effort, like every loop step.
    """
    app_id = _read_key("GITHUB_APP_ID")
    if not app_id or not PEM_FILE.exists():
        return False
    try:
        adapter = GitHubAdapter(
            app_id=int(app_id), private_key_path=PEM_FILE, repo="roykollensvendsen/dev-org"
        )
        snapshots = _loop_merge_snapshots(adapter)
    except Exception:  # noqa: BLE001 - an unreadable board means no mergeable-now verdict
        return False
    return any(not bool(s.get("draft")) for s in snapshots)


def _escalation_loop_running() -> bool:
    """Whether a ``work --loop`` process is alive.

    Mirrors the health view's own read; an unreadable process table means
    ``False`` (conservative), but the loop-down case also needs a restart that
    was tried, so a plain read failure alone does not raise it.
    """
    ps = shutil.which("ps")
    if ps is None:
        return False
    try:
        probe = subprocess.run(  # noqa: S603 - ps with our own literal arguments
            [ps, "-eo", "args="],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except OSError, subprocess.TimeoutExpired:
        return False
    return any("dev-org work --loop" in line for line in probe.stdout.splitlines())


def _escalation_restart_tried(records: list[dict[str, object]], now: datetime) -> bool:
    """Whether dev-org itself tried a restart recently, from its own log.

    A restart event inside the recent window is that trial; without one the
    loop-down case stays quiet, because DEL-R59 only acts after a restart
    alone was tried.
    """
    bound = 60 * 60
    for record in records:
        if not isinstance(record, dict):
            continue
        if str(record.get("event_type") or "").startswith("loop.restart"):
            at = _record_moment(record.get("occurred_at"))
            if at is not None and (now - at).total_seconds() <= bound:
                return True
    return False


def _escalation_alarm_age() -> float | None:
    """How long the same alarm has stood in the health view, or None.

    Reads the blockage notice file's age when it exists; a blockage is the
    clearest standing alarm. The health view's other alarms (LOOP DOWN,
    MERGE SILENT) are covered by the loop-down and no-merge cases, so this
    helper reads the ``BLOCKED`` notice as the standing-alarm representative.
    """
    blocked = CONFIG_DIR / "BLOCKED.md"
    if not blocked.exists():
        return None
    try:
        age = datetime.now(UTC).timestamp() - blocked.stat().st_mtime
    except OSError:
        return None
    return max(age, 0.0)


def _repo_scripts() -> pathlib.Path | None:
    """The checkout's ``scripts`` directory, or None when it cannot be found.

    ``night-blockage.sh`` lives in the repository, not the installed package,
    so the loop locates it from the git root that contains this module (the
    same source the ``checkout_staleness`` guard resolves). None when the dir
    is not a git checkout.
    """
    git = shutil.which("git")
    if git is None:
        return None
    here = pathlib.Path(__file__).resolve().parent
    done = subprocess.run(  # noqa: S603 - git with our own arguments
        [git, "-C", str(here), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if done.returncode != 0 or not done.stdout.strip():
        return None
    return pathlib.Path(done.stdout.strip()) / "scripts"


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
        app_id = _read_key("GITHUB_APP_ID")
        if not app_id or not PEM_FILE.exists():
            return None

        def reader(_: object) -> DeliveryWork:
            # The concrete gateway is composed here (ADR-DEV-012); the core
            # measure owns the best-effort contract around the call.
            adapter = GitHubAdapter(app_id=int(app_id), private_key_path=PEM_FILE, repo=repo)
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


def _delivery_event_sink(
    durable: Callable[[dict[str, object]], None] | None = None,
) -> Callable[[dict[str, object]], None]:
    """A best-effort observation writer for the delivery runner's events (t-GH-459).

    The runner journals its preservation and reuse of an aborted attempt's work
    (``attempt.preserved`` / ``attempt.reused``) through this sink, appending
    each record to the same ``follow.jsonl`` the loop and engine already write,
    so a preserved-and-reused delivery is observable in the follow trace. The
    records carry the runner's own ``task_id``/``attempt_id``, shaped exactly
    like the engine's, so they merge into one work-view row. The same record is
    also appended to the durable store (the authoritative event sink), so the
    runner's own events feed the durable log continuously and never wait for a
    ``reconstruct`` (t-GH-619). ``durable`` is an optional already-built durable
    appender shared with the engine so a delivery does not open extra
    connections; when omitted the sink builds its own best-effort one. The sink
    is best-effort: a trace or durable write failure never fails the delivery.
    """
    trace = CONFIG_DIR / "follow.jsonl"
    durable = _durable_event_sink() if durable is None else durable
    log = _log_store_writer()

    def sink(record: dict[str, object]) -> None:
        try:
            with trace.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")
        except OSError:
            return
        # The same event reaches the log store `dev-org log` reads, so the log
        # page shows the delivery's live work (t-GH-726); best-effort.
        log(record)
        if durable is not None:
            try:
                durable(record)
            except Exception:  # noqa: BLE001 - a durable-log write never fails the delivery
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
    """Every delivery branch in the local clone (GIT-E8), or [] on failure.

    Only branches dev-org itself would have named are listed (GIT-R2): a
    reused generation-1 form (``devorg-t-GH-<n>-fix``) or a person's branch
    is not dev-org's, so the clean-up never touches it.
    """
    git = shutil.which("git")
    if git is None:
        return []
    try:
        probe = subprocess.run(  # noqa: S603 - git with our own arguments
            [git, "-C", repo, "branch", "--list", "devorg/*"],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except OSError:
        return []
    return [line.strip() for line in probe.stdout.splitlines() if is_delivery_branch(line.strip())]


def _branch_issue_number(branch: str) -> str:
    """The bare issue number a delivery branch names, or "" when it names none.

    Reads ``devorg/<n>-<slug>`` and the generation-1 ``devorg-t-GH-<n>-fix``
    form alike, so the board can tell whether an issue already has an open PR
    whichever of dev-org's own branch shapes carries it. A person's branch, or
    a branch that is not dev-org's, yields "" so it never claims an issue.
    """
    text = str(branch or "")
    if text.startswith("devorg-t-GH-"):
        return text[len("devorg-t-GH-") :].split("-", 1)[0]
    if text.startswith("devorg/"):
        return text[len("devorg/") :].split("-", 1)[0]
    return ""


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
    """Remove a git worktree, keeping its folder aside first (best-effort).

    The worktree folder dev-org is about to remove is moved whole under the
    state keep tree (t-GH-873), so a clean-up can never lose the working copy
    for good; git's registration is then pruned. A folder that cannot be kept
    is left where it is, never force-removed. Best-effort and idempotent.
    """
    git = shutil.which("git")
    worktree = pathlib.Path(path)
    state = forms.state_dir()
    if git is not None and worktree.is_dir():
        try:
            keep.move_folder_aside(worktree, state)
            subprocess.run(  # noqa: S603 - git with our own arguments
                [git, "-C", repo, "worktree", "prune"],
                capture_output=True,
                check=False,
                timeout=30,
            )
            keep.purge_expired(state)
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


def _loop_stop_marker() -> Callable[[], str | None]:
    """Return who asked for a loop-wide stop, or None when none is pending.

    The marker (``STATE_DIR/loop-stop`` of DEL-R28) is a durable one-line JSON
    request naming its author (t-GH-828). A request is pending when the marker
    exists; its author is the ``by`` value. An empty or legacy marker still
    signals a pending request but its author is unknown and is reported as
    ``author unknown``, so a stop no one can name stops the loop exactly as
    before. The marker is consumed by the loop when it handles the request, so
    one request stops the loop once and a later, intentional start (blue/green
    take-over) is not stopped by a stale marker.
    """
    return _marker_author_caller(STOP_MARKER)


def _marker_author_caller(marker: pathlib.Path) -> Callable[[], str | None]:
    """Bind the author read to one marker path for a loop.

    The cross-process ``stop_requested`` surface (ADR-DEV-012) is a callable
    the loop polls at each cycle boundary. It returns the author who asked,
    or None when no stop is pending, so the loop knows both that it must stop
    and who asked (t-GH-828).
    """

    def read_author() -> str | None:
        """The author the marker names, or None when no request is pending."""
        if not marker.exists():
            return None
        try:
            text = marker.read_text(encoding="utf-8")
        except OSError:
            return "author unknown"
        if not text.strip():
            return "author unknown"
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return "author unknown"
        by = data.get("by") if isinstance(data, dict) else None
        return by if isinstance(by, str) and by else "author unknown"

    return read_author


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

    It records whether the summary was shown, how many rendered lines are
    currently on screen, and the delivery context each refresh has seen so far.

    ``--watch`` must not grow the terminal (issue #302 follow-up): it shows the
    summary once, then updates the last step's line in place as it advances,
    and only a genuinely new distinct step appends a new line. Keeping the
    summary flag and the on-screen line count in one object lets the render
    rewrite exactly the block it drew, so a refresh never leaves orphaned lines
    or repeats the summary.

    ``lanes`` remembers the lane, node and pull request of each (task, attempt)
    a refresh has already seen. A live watch only fetches the events after the
    cursor, so a ``loop.picked``/``session.started`` that arrived in an earlier
    refresh is not in the same batch as the ``task.progress`` it runs behind;
    carrying the context forward keeps the lane (and node and PR) named on
    every line of an active delivery, across refresh boundaries (t-GH-607).
    """

    summary_shown: bool = False
    lines_shown: int = 0
    lanes: dict[tuple[str, str | None], dict[str, str]] = dataclasses.field(default_factory=dict)
    #: A delivery's own follow pane sets this once its watched task's ``cleanup.done``
    #: is in the stream, so the watch stops refreshing a finished delivery (t-GH-769).
    ended: bool = False


def _follow_cursor_path(reader: str) -> pathlib.Path:
    """The cursor file for one reader: ``follow-cursor.<reader>``."""
    return CONFIG_DIR / f"follow-cursor.{reader}"


def _follow_once(
    cursor_path: pathlib.Path,
    *,
    watch: bool = False,
    state: _FollowWatchState | None = None,
    stop_task: str | None = None,
) -> tuple[bool, tuple[object, ...] | None]:
    """One follow refresh for one reader's cursor.

    Returns ``(had_events, identity)``: whether new events were shown, and the
    identity of the last rendered step (or None). The live ``--watch`` loop
    uses ``identity`` to update the last line in place when only the poll
    count/time of the same step changed, instead of appending a new line every
    refresh (issue #302 follow-up). ``stop_task`` is a delivery's own follow
    pane (``--cursor devorg-<task>``): once that task's ``cleanup.done`` is in
    the stream the pane has nothing left to show, so ``state.ended`` is set and
    the view stops instead of refreshing a finished delivery (t-GH-769).
    """
    cursor = _read_follow_cursor_path(cursor_path)
    batch = _durable_follow_batch(cursor)
    trace = CONFIG_DIR / "follow.jsonl"
    if batch is None:
        # No durable log: fall back to the temporary trace and say so.
        return _follow_recovery(trace, behind=False)
    events, latest, started_fresh = batch
    if not events:
        # A durable store that holds nothing while the recovery trace has events
        # is the torn/missing case (t-GH-619): show the recovery copy with a
        # degradation banner instead of a silently empty timeline.
        if _recovery_trace_has_events(trace):
            return _follow_recovery(trace, behind=True)
        if started_fresh:
            print("dev-org follow: the event log is empty.")  # noqa: T201
        return False, None
    if events and _durable_behind_recovery(events[-1], trace):
        # The store is reachable but far behind the trace (a fresh or partial
        # store): show the recovery copy in the interim, never a stale timeline.
        return _follow_recovery(trace, behind=True)
    if (
        stop_task
        and state is not None
        and any(event.event_type == "cleanup.done" and event.task_id == stop_task for event in events)
    ):
        state.ended = True
    identity = _print_follow_batch(events, started_fresh=started_fresh, watch=watch, state=state)
    _write_follow_cursor_path(cursor_path, latest)
    return True, identity


def _recovery_trace_has_events(trace: pathlib.Path) -> bool:
    """Whether the recovery trace holds any well-formed event."""
    return bool(_read_trace_records(trace))


def _trace_latest_occurred(trace: pathlib.Path) -> datetime | None:
    """The newest ``occurred_at`` of the recovery trace, or None when empty."""
    newest: datetime | None = None
    for record in _read_trace_records(trace):
        occurred = record.get("occurred_at")
        if not occurred:
            continue
        try:
            at = _parse_ts(occurred)
        except ValueError:
            continue
        if newest is None or at > newest:
            newest = at
    return newest


def _durable_behind_recovery(durable_latest: Event, trace: pathlib.Path) -> bool:
    """Whether the durable store's newest event is far behind the recovery trace.

    The durable store is the authoritative event sink and the JSONL trace the
    recovery copy (t-GH-619). When the trace's newest event is meaningfully
    newer than the durable's, the store is fresh-or-partial; the view should
    show the recovery copy in the interim rather than a silently stale
    timeline. An event with no timestamp counts as behind whenever the trace
    holds anything.
    """
    newest = _trace_latest_occurred(trace)
    if newest is None:
        return False
    durable_at = durable_latest.occurred_at
    if durable_at is None:
        return True
    return newest - durable_at > timedelta(seconds=_FOLLOW_DURABLE_STALE_S)


def _follow_recovery(trace: pathlib.Path, *, behind: bool) -> tuple[bool, None]:
    """Show the recovery trace when the durable store cannot be trusted.

    ``behind`` is True when the durable store is reachable but empty or far
    behind the trace (the #614 degradation banner), False when the store is
    unreachable. Either way the view says why it is showing the recovery copy
    rather than a silently stale timeline. Returns ``(False, None)`` so a live
    ``--watch`` never treats recovered trace rows as durable-bound events.
    """
    store = InMemoryStore()
    loaded = _load_trace(trace, store)
    if not loaded:
        message = (
            "dev-org follow: the event log is empty."
            if behind
            else "dev-org follow: no events yet (durable log unreachable, trace empty)."
        )
        print(message)  # noqa: T201
        return False, None
    if behind:
        print(  # noqa: T201
            "dev-org follow: the durable event log is empty or behind the trace; "
            "showing the recovery trace in the interim."
        )
    else:
        # Unreachable: announce it loudly. The banner names the failed
        # component, the cause and the check command (t-GH-614).
        for line in cli_view.degraded_log_banner(
            note="showing the temporary trace: partial history, not the live event stream"
        ):
            print(line)  # noqa: T201
    rows = WorkView(store=store).snapshot()
    if not rows:
        print(f"dev-org follow: read {loaded} trace events but no work rows; nothing to show")  # noqa: T201
        return False, None
    for row in rows:
        # A trace session is never presented as a running one: it is labelled
        # partial, whatever its own recorded status (t-GH-614).
        progress = (
            str(row["last_verified_progress"]) if row["last_verified_progress"] else "no progress recorded"
        )
        print(f"  partial  {row['task_id']}: {progress}")  # noqa: T201
    return False, None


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
    prior: dict[tuple[str, str | None], dict[str, str]] | None = state.lanes if state is not None else None
    steps = _collapse_steps(events)
    identity = steps[-1].identity if steps else None
    lines = _fitted_lines(_render_follow_lines(events, prior=prior), wrap=not watch)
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
    _merge_follow_context(state, events)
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


def _merge_follow_context(state: _FollowWatchState, events: list[Event]) -> None:
    """Advance the live watch's remembered delivery context by one batch.

    A live watch fetches only the events after its cursor, so the ``loop.picked``
    and ``session.started`` of a delivery can arrive in an earlier refresh than
    the ``task.progress`` it runs behind. The state keeps the newest lane, node
    and pull request of each (task, attempt) so the later batch still names them
    on every line (t-GH-607). A close frees the lane so a restarted run is not
    mislabelled; a pick or PR in this batch overrides what was remembered.
    """
    for event in events:
        if not event.task_id or not isinstance(event.payload, dict):
            continue
        payload = event.payload
        key = (event.task_id, event.attempt_id)
        held = state.lanes.setdefault(key, {})
        if event.event_type == "loop.picked":
            if isinstance(payload.get("lane"), str):
                held["lane"] = str(payload["lane"])
        elif event.event_type in ("loop.delivered", "loop.failed"):
            state.lanes.pop(key, None)
        elif event.event_type == "session.started":
            if isinstance(payload.get("node"), str):
                held["node"] = str(payload["node"])
            if isinstance(payload.get("model"), str):
                held["model"] = str(payload["model"])
        elif event.event_type == "pr.opened" and isinstance(payload.get("pr"), (int, str)):
            held["pr"] = str(payload["pr"])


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
        for line in cli_view.degraded_log_banner(
            note="a backward look needs the durable log; nothing to show"
        ):
            print(line)  # noqa: T201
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
        return OpenCodeApcAdapter(
            model=_engine_model(),
            engine_env=_engine_env(_engine_model()),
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


@dataclasses.dataclass
class _TraceTail:
    """Read an appended JSONL trace only from where it stopped (t-GH-769).

    A refresh that keeps running as one process must not re-read the whole
    (147k-line) trace every round: this reads just the bytes appended since
    the last read — ``seek`` to the remembered offset, read to the end, parse
    the new lines — and advances the offset to the new end. On the first read,
    or after the file shrank (rotated or reset), the offset is taken back to
    the start so the view seeds itself once and then only reads what is new
    from the next round. Nothing here re-reads a line it already saw.
    """

    path: pathlib.Path
    offset: int | None = None

    def read(self) -> list[dict[str, object]]:
        """The trace records appended since the last read; advances the offset.

        Empty on a missing or unreadable trace. The first read (or one after a
        rotated, smaller trace) covers the whole file to seed the view; every
        later read returns only the newly appended lines.
        """
        try:
            size = self.path.stat().st_size
        except OSError:
            return []
        if self.offset is None or self.offset > size:
            self.offset = 0
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                handle.seek(self.offset)
                chunk = handle.read()
                self.offset = handle.tell()
        except OSError:
            return []
        records: list[dict[str, object]] = []
        for line in chunk.splitlines():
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

#: How far the durable store may lag the recovery trace before a ``follow`` view
#: calls it "behind" and shows the recovery copy in the interim (t-GH-619). The
#: threshold is minutes, not seconds, so a few moments of normal buffering never
#: turns the view over to the trace.
_FOLLOW_DURABLE_STALE_S = 300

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
    #: The parallel lane and the node the delivery runs in, and its pull
    #: request, when the log records them for this (task, attempt).
    lane: str | None = None
    node: str | None = None
    pr: str | None = None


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
    subject) through the same description the work view uses; a delivered
    delivery names how much work its PR actually did (t-GH-501); a session
    start is labelled so the stream is not a silent gap.
    """
    payload = event.payload if isinstance(event.payload, dict) else {}
    if event.event_type == "task.progress":
        return _describe_payload(payload)
    if event.event_type == "loop.delivered":
        work = DeliveryWork.from_dict(payload.get("work") if isinstance(payload.get("work"), dict) else {})
        line = delivery_work_line(work)
        return f"delivered {line}" if line and line != "work unknown" else "delivered"
    if event.event_type == "session.started":
        return "session started"
    if event.event_type == "loop.restart_wait":
        return _restart_wait_insight(payload)
    text = payload.get("text")
    if isinstance(text, str) and text.strip():
        return f"{text.strip()[:120]}"
    return ""


def _restart_wait_insight(payload: dict[str, object]) -> str:
    """The ``loop.restart_wait`` insight: the deliveries still waited for.

    A graceful restart waits for a still-writing delivery (t-GH-878); the
    insight names the deliveries it waits for and since how long, so the live
    follow view is not a silent idle while a lane runs on.
    """
    waiting = payload.get("waiting")
    waited = payload.get("waited_for_s")
    when = f" ({waited}s)" if isinstance(waited, int) else ""
    names = (
        ", ".join(f"#{number}" for number in waiting)
        if isinstance(waiting, list) and waiting
        else "the running delivery"
    )
    return f"restart waits for {names} to stop writing; {when}"


def _follow_context(
    events: list[Event],
    *,
    prior: dict[tuple[str, str | None], dict[str, str]] | None = None,
) -> dict[tuple[str, str | None], dict[str, str]]:
    """The lane, node and pull request of each (task, attempt), as the log tells it.

    Walk the events once, oldest first. ``loop.picked`` opens a delivery's lane
    with the lane the payload names and ``loop.delivered``/``loop.failed`` close
    it, so a ``task.progress`` row of a live delivery inherits its lane. The
    node comes from ``session.started`` and the pull request from ``pr.opened``.
    Only the newest value of each survives, so the map answers "what does this
    delivery run as right now".

    ``prior`` carries the context an earlier live-watch refresh already saw (the
    pick, the session start), so a ``task.progress`` event that arrives in a
    later refresh without its pick in the same batch still names its lane, node
    and PR (t-GH-607). A pick in this batch overrides it; a close clears it.
    """
    context: dict[tuple[str, str | None], dict[str, str]] = {}
    if prior:
        context = {key: dict(value) for key, value in prior.items()}
    for event in events:
        if not event.task_id:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        key = (event.task_id, event.attempt_id)
        state = context.setdefault(key, {})
        if event.event_type == "loop.picked":
            lane = payload.get("lane")
            if isinstance(lane, str):
                state["lane"] = lane
        elif event.event_type in ("loop.delivered", "loop.failed"):
            state.pop("lane", None)
        elif event.event_type == "session.started":
            node = payload.get("node")
            if isinstance(node, str):
                state["node"] = node
        elif event.event_type == "pr.opened" and isinstance(payload.get("pr"), (int, str)):
            state["pr"] = str(payload["pr"])
    return context


def _collapse_steps(
    events: list[Event],
    *,
    prior: dict[tuple[str, str | None], dict[str, str]] | None = None,
) -> list[_FollowStep]:
    """Collapse consecutive identical poll rows into one step (issue #199).

    Each event becomes a step, except a ``task.progress``/``files`` row
    identical to its immediate predecessor, which is folded into it with a
    count. This is the throttle that keeps ~30 poll rows from flooding the
    view while the raw log still carries every event. Each step also carries
    the lane, node and pull request of its delivery, so the stream names who
    is doing what and where on every line of an active delivery (t-GH-607).
    ``prior`` carries the delivery context an earlier live-watch refresh saw, so
    a step whose pick came in a previous batch still names its lane.
    """
    steps: list[_FollowStep] = []
    # The final node/model/PR facts per delivery (static), and the live lane
    # per (task, attempt) advanced in time as the events are consumed, so a
    # delivered delivery's rows still show the lane it ran in up to the close.
    context = _follow_context(events, prior=prior)
    live_lanes: dict[tuple[str, str | None], str | None] = {}
    if prior:
        for prior_key, prior_value in prior.items():
            if "lane" in prior_value:
                live_lanes[prior_key] = prior_value["lane"]
    for event in events:
        key = _step_key(event)
        at = event.occurred_at or event.recorded_at
        if steps and steps[-1].identity == key:
            step = steps[-1]
            step.count += 1
            if at and (step.last_occurred_at is None or at > step.last_occurred_at):
                step.last_occurred_at = at
            continue
        ekey: tuple[str, str | None] = (event.task_id or "", event.attempt_id)
        payload = event.payload if isinstance(event.payload, dict) else {}
        if event.event_type == "loop.picked" and isinstance(payload.get("lane"), str):
            live_lanes[ekey] = str(payload["lane"])
        elif event.event_type in ("loop.delivered", "loop.failed"):
            # The close row still names the lane it closed, then the lane is
            # freed so later events of a restarted run are not mislabelled.
            step_lane = payload.get("lane") if isinstance(payload.get("lane"), str) else live_lanes.get(ekey)
            live_lanes[ekey] = None
            _ctx = context.get(ekey, {})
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
                    lane=step_lane,
                    node=_ctx.get("node"),
                    pr=_ctx.get("pr"),
                )
            )
            continue
        _ctx = context.get(ekey, {})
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
                lane=live_lanes.get(ekey),
                node=_ctx.get("node"),
                pr=_ctx.get("pr"),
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


def _render_follow_lines(
    events: list[Event],
    *,
    prior: dict[tuple[str, str | None], dict[str, str]] | None = None,
) -> list[str]:
    """The follow rows for events: throttled, with payload insight and identity.

    Renders the distinct steps (repeats collapsed), carrying on each row the
    moment, event type, task, attempt, lane, engine/source, model and node, and
    the payload insight (files changed, commit subject, pull request). The
    engine/model/attempt/lane identifiers match what the tmux pane shows, so
    the CLI and the pane tell the same story (issue #183, #199; t-GH-607).
    ``prior`` carries the delivery context an earlier live-watch refresh saw, so
    a row whose pick came in a previous batch still names its lane and node.
    """
    models = _follow_model_map(events)
    pr_at = _follow_pr_opened_at(events)
    lines: list[str] = []
    for step in _collapse_steps(events, prior=prior):
        at = step.occurred_at
        time = cli_view.clock_seconds(at) if at else "??:??:??"
        task = step.task_id or "-"
        attempt = step.attempt_id or "-"
        lane = step.lane or "-"
        node = step.node or "-"
        batch_model = models.get((step.task_id, step.attempt_id)) if step.task_id else None
        prior_model = (
            (prior.get((step.task_id or "", step.attempt_id)) or {}).get("model")
            if prior and step.task_id
            else None
        )
        model = batch_model or prior_model or "-"
        count = f" x{step.count}" if step.count > 1 else ""
        # A pull request renders on a row only once the log shows it opened:
        # before that the delivery is still working and has no PR yet (t-GH-607).
        opened = pr_at.get((step.task_id, step.attempt_id)) if step.task_id else None
        pr = step.pr if opened is not None and at is not None and opened <= at else None
        parts = [
            f"{time}  ",
            f"{step.event_type:<20}",
            f"task={task:<14}",
            f"attempt={attempt:<24}",
            f"lane={lane:<3}",
            f"engine={step.source:<9}",
            f"model={model}",
            f"node={node}",
        ]
        if pr:
            parts.append(f" pr=#{pr}")
        if step.insight:
            parts.append(f" {step.insight}")
        if count:
            parts.append(count)
        lines.append("  " + " ".join(parts))
    return lines


def _follow_pr_opened_at(events: list[Event]) -> dict[tuple[str, str | None], datetime]:
    """The moment each (task, attempt)'s pull request opened, from ``pr.opened``.

    Only the first ``pr.opened`` for a delivery counts, so a row before the PR
    opens renders no PR number and a row after it does — the operator sees
    ``pick -> work -> PR`` in one stream (t-GH-607).
    """
    when: dict[tuple[str, str | None], datetime] = {}
    for event in events:
        if event.event_type != "pr.opened" or not event.task_id or event.occurred_at is None:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        if not isinstance(payload.get("pr"), (int, str)):
            continue
        key = (event.task_id, event.attempt_id)
        if key not in when or event.occurred_at < when[key]:
            when[key] = event.occurred_at
    return when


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


def _ensure_loop_labels(repo: str) -> tuple[str, ...]:
    """Create the BOARD-R9 labels a loop start finds missing, never an area: one.

    The loop knows exactly the table's labels. An existing label keeps its
    colour and description; a missing one is created with the description
    the table gives. Best effort: an unreadable or unwritable board leaves
    the loop to run as before, since labels only steer the pick.
    """
    if repo.startswith("local:"):
        return ()
    gh = _gh()
    probe = subprocess.run(  # noqa: S603 - gh with our own arguments
        [gh, "label", "list", "-R", repo, "--limit", "200", "--json", "name"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if probe.returncode != 0:
        return ()
    try:
        listed = json.loads(probe.stdout)
    except ValueError:
        return ()
    existing = {str(item.get("name")) for item in listed if isinstance(item, dict) and item.get("name")}

    def create(name: str, description: str) -> None:
        subprocess.run(  # noqa: S603 - gh with our own arguments
            [gh, "label", "create", name, "-R", repo, "--description", description],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )

    return ensure_labels(existing, create)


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
    parsed = {str(issue["number"]): parse_issue(str(issue.get("body") or "")) for issue in issues}
    needed = {str(number) for form in parsed.values() for number in form.depends_on}
    closed = _closed_dependency_states(gh, repo, needed - open_numbers)
    held_by_prs = issues_held_by_open_prs(_open_prs(gh, repo), branch_issue=_branch_issue_number)
    result: list[BoardIssue] = []
    for issue in issues:
        number = str(issue["number"])
        labels = frozenset(str(label["name"]) for label in (issue.get("labels") or []))
        body = str(issue.get("body") or "")
        dependencies = dependency_states(
            body,
            open_numbers=open_numbers,
            closed=closed,
        )
        result.append(
            BoardIssue(
                external_id=number,
                title=str(issue["title"]),
                labels=labels,
                has_open_pr=number in held_by_prs,
                body=body,
                dependencies=dependencies,
            )
        )
    return result


def _open_prs(gh: str, repo: str) -> list[dict[str, object]]:
    """Every open pull request on the board, with branch and body, in one read.

    Feeds the per-issue ``has_open_pr`` flag of ``_fetch_open_issues``: an
    issue is held by the open pull request on its own delivery branch and by
    any open pull request whose body says it closes the issue (issue #1011).
    One combined call replaces the old per-issue ``gh pr list --head`` (an
    N+1 that pushed a cold ``dev-org status`` to ~52 s, issue #527). Best
    effort: a failed read or unparsable answer yields no pull requests, so
    the flag reads false and the command the board backs never crashes.
    """
    probe = subprocess.run(  # noqa: S603 - gh with our own arguments
        [
            gh,
            "pr",
            "list",
            "-R",
            repo,
            "--state",
            "open",
            "--limit",
            "500",
            "--json",
            "number,headRefName,body",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if probe.returncode != 0:
        return []
    try:
        prs = json.loads(probe.stdout)
    except json.JSONDecodeError:
        return []
    if not isinstance(prs, list):
        return []
    return [pr for pr in prs if isinstance(pr, dict)]


def _closed_dependency_states(gh: str, repo: str, numbers: set[str]) -> dict[str, str]:
    """The state of each closed dependency: completed, or not planned.

    One read of the closed issues, made only when a ``## Depends on`` number
    is not on the open board. A dependency GitHub cannot show is left out,
    and the parser then reports it as no issue here.
    """
    if not numbers:
        return {}
    probe = subprocess.run(  # noqa: S603 - gh with our own arguments
        [
            gh,
            "issue",
            "list",
            "-R",
            repo,
            "--state",
            "closed",
            "--limit",
            "500",
            "--json",
            "number,stateReason",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if probe.returncode != 0:
        return {}
    states: dict[str, str] = {}
    for item in json.loads(probe.stdout):
        number = str(item.get("number"))
        if number in numbers:
            reason = str(item.get("stateReason") or "").upper()
            states[number] = "not_planned" if reason == "NOT_PLANNED" else "completed"
    return states


def _fetch_local_issues(directory: str) -> list[BoardIssue]:
    """Open issues from the file-based local board adapter (issue #335 AC4).

    Reads every issue file the ``LocalBoard`` stores (one JSON file per
    issue, skip the ``Done`` ones), in the same shape the GitHub path
    produces: labels, body, open PR and resolved dependencies. A local
    board has no PR state, so ``has_open_pr`` stays false and a ``## Depends
    on`` reference counts only while the referenced issue is also on the
    board — matching the open-set resolution of the GitHub path.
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
        dependencies = {
            str(dep): ("open" if str(dep) in open_numbers else "completed")
            for dep in parse_issue(body).depends_on
        }
        result.append(
            BoardIssue(
                external_id=external_id,
                title=str(raw.get("title") or external_id),
                labels=labels,
                body=body,
                dependencies=dependencies,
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
    every active row into a ``devorg-<task>`` session (issue #183). When a
    delivery is starting (``start`` is set) the single ``devorg`` session's
    frame and the starting issue's delivery window are also created (TMUX-R1,
    TMUX-R2). Best-effort and silent on no work: a failure to reconcile (no
    trace, no tmux, no rows) never stops a delivery. Returns the names that
    were reconciled.

    TMUX-R32 — this is the *automatic* path (a delivery starting, ``dev-org
    start``): it lays out nothing until the operator has asked. It is gated on
    ``operator_asked()``, the one ``devorg`` session being open and dev-org's
    own; ``dev-org attach`` and ``dev-org tmux --apply`` are the explicit ask
    commands and are not gated here. Once the operator asks, deliveries get
    their windows as before, and once the ``devorg`` session is closed the
    gate closes again.
    """
    sessions: list[str] = []
    try:
        if not TmuxSessions().operator_asked():
            return sessions
        names, diagnostics = _reconcile_tmux(rows or [], start=start)
        diagnostics.extend(_ensure_tmux_frame(start))
    except OSError:
        return sessions
    for diagnostic in diagnostics:
        print(f"dev-org tmux: {diagnostic}", file=sys.stderr)  # noqa: T201
    return names


def _ensure_tmux_frame(start: dict[str, object] | None) -> list[str]:
    """Lay the one ``devorg`` session's frame and the starting issue's window.

    ``TMUX-R1`` — the single ``devorg`` session (window 0 ``status``, window 1
    ``loop``) is created by ``dev-org start``/``deliver``. ``TMUX-R2`` — the
    delivery window for the issue being started is created when it is not
    there already. ``TMUX-R13`` — window 0 runs the overview and window 1
    runs ``dev-org log --follow``. Best-effort: a tmux problem is a
    diagnostic, never an error that stops the delivery (TMUX-R30). Returns
    diagnostics.
    """
    if start is None:
        return []
    service = TmuxSessions(
        window_commands={
            "status": _overview_view_command(),
            "loop": _log_window_command(),
        },
        server=DEVORG_TMUX_SERVER,
    )
    diagnostics = service.ensure_devorg_frame()
    external = str(start.get("external_id") or "")
    number = "".join(char for char in external if char.isdigit())
    if number:
        issue = int(number)
        _window_id, issue_diagnostics = service.ensure_issue_window(issue)
        diagnostics.extend(issue_diagnostics)
    return diagnostics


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
    service = TmuxSessions(view_command=view, history_command=history, server=DEVORG_TMUX_SERVER)
    names, diagnostics = service.apply(rows)
    # Sessions whose deliveries ended must not linger and look "in flight"
    # (issue #216): remove every dev-org-owned session that is not an active
    # row. Remove only by the ownership marker, never by name prefix
    # (t-GH-688): an operator session that merely starts with ``devorg-`` is
    # never matched. Only do this when we actually know the active set: with
    # no rows at all (an empty trace — e.g. an operator cleared it, or check
    # reset it) the list is "unknown", not "empty", and killing everything
    # would drop an active delivery's session (observed live on #217). So the
    # guard is `rows` truthy, not the reconciled names.
    if rows:
        stale = service.remove_stale(names)
        for name in stale:
            if name == "__server_exited__":
                diagnostics.append(
                    "the dev-org tmux server exited after the removal pass; "
                    "it will be recreated on the next attach (t-GH-688)"
                )
                continue
            diagnostics.append(f"{name}: delivery ended; session removed")
    return names, diagnostics


def _tmux_server_up() -> bool:
    """Whether a tmux server is up, without ever starting one (TMUX-R23).

    tmux starts a server for almost any command it is given, so the loop's
    reconcile must not call tmux when none is running. ``TMUX`` in the
    environment means this very process runs inside one; otherwise the default
    socket file at least exists. This never runs ``tmux`` itself, so it cannot
    start a server by accident.
    """
    if os.environ.get("TMUX"):
        return True
    tmp = os.environ.get("TMUX_TMPDIR") or os.environ.get("TMPDIR") or "/tmp"  # noqa: S108 - tmux's socket dir
    try:
        # tmux's default socket in a socket dir is the file named `default`;
        # a `-L`/`-S` name is started only by a command allowed to. With no
        # `default` socket there is no server, and scanning never starts one.
        return any(entry.name == "default" for entry in os.scandir(tmp))
    except OSError:
        return False


def _tmux_tick() -> None:
    """Put the one ``devorg`` session in order while the loop runs (TMUX-R23).

    Reads the follow trace, decides which issues should have a delivery window
    (from their first ``delivery.started`` up to their ``cleanup.done``), and
    reconciles the one ``devorg`` session — opening what is missing and
    closing windows whose deliveries were cleaned up. It never starts a tmux
    server itself (TMUX-R1, TMUX-R23): when none is up it leaves the session
    alone, and a tmux refusal is a diagnostic, never an error.

    TMUX-R32 — the loop lays out tmux only when the operator has asked. It
    therefore also does nothing while the one ``devorg`` session is not open
    and dev-org's own (``operator_asked()`` is False): the session the loop
    would keep in order comes into existence only via ``dev-org attach`` or
    ``dev-org tmux --apply``. Once the operator closes that session, the tick
    lays out nothing again.
    """
    if not _tmux_server_up():
        return
    service_bound = TmuxSessions(
        window_commands={
            "status": _overview_view_command(),
            "loop": _log_window_command(),
        }
    )
    if not service_bound.operator_asked():
        return
    issues = _tmux_tick_issues()
    _windows, diagnostics = service_bound.reconcile(issues)
    for diagnostic in diagnostics:
        print(f"dev-org tmux: {diagnostic}", file=sys.stderr)  # noqa: T201
    del _windows


def _tmux_tick_issues() -> list[int]:
    """The issues that should carry a ``devorg`` delivery window right now.

    Each issue keeps a window from its first ``delivery.started`` until its
    ``cleanup.done`` (TMUX-R3, TMUX-R22), whatever else happened to it; a
    window the operator closed comes back only because the issue is still in
    this list (its state changed), never without a reason.
    """
    store = log_store()
    try:
        records = store.read_all()
    except OSError, ValueError, RuntimeError:
        return []
    started: set[int] = set()
    cleaned: set[int] = set()
    for record in records:
        issue = record.issue
        if issue is None:
            continue
        if record.event_type == "delivery.started":
            started.add(issue)
        elif record.event_type == "cleanup.done":
            cleaned.add(issue)
    return sorted(issue for issue in started if issue not in cleaned)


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
    # The pane runs one dev-org process: it prints the banner once, then
    # ``exec``s the live follow loop so follow becomes the pane's own process
    # and has its own cursor (--cursor devorg-<task>, never the operator's
    # stream, #302). When the delivery's follow exits (its delivery has
    # ended), ``exec`` means the shell is gone with it, so the pane stops
    # refreshing instead of being restarted around a ``while true`` (t-GH-769).
    loop = f"{banner} echo; exec dev-org follow --watch 5 --cursor devorg-{task_id} 2>/dev/null"
    return f"sh -c {shlex.quote(loop)}"


def _log_window_command() -> str:
    """Window 1's pane command: the whole log, following (TMUX-R13, LOG-R19).

    ``dev-org log --follow`` is the one window that scrolls. It owns its own
    lines and its live line (the log page, LOG-R19); closing it stops
    nothing, because the loop does not run in it (OD-TMUX-5).
    """
    return "dev-org log --follow"


def _transcript_command(issue: int) -> str:
    """A delivery window's transcript pane: the session, redrawn in place.

    The right pane of a delivery window at 120 columns or more shows what the
    engine told it (TMUX-E8): ``dev-org session --task t-GH-<issue>``, drawn
    again every 5 seconds so the transcript stays current. The window names
    the issue by number, and its task is ``t-GH-<issue>`` by the loop's own
    naming (the drill-in task id, as ``_issue_number`` reads it back).
    """
    loop = f"while true; do clear; dev-org session --task t-GH-{issue} 2>/dev/null; sleep 5; done"
    return f"sh -c {shlex.quote(loop)}"


def _overview_view_command() -> str:
    """Window 0's pane command: the overview, redrawn in place every 5 seconds.

    The pane shows what ``dev-org status`` prints at its own width, with
    seconds in the read time, and shrinks TODAY, NEXT, CHECKING and RUNNING
    to their heading until the pane holds them (TMUX-E4, TMUX-R13).
    ``dev-org status --watch`` is one process: it reads the trace only from
    where it stopped, redraws the overview in place on its own cadence, and
    never starts a fresh ``dev-org status`` (and a whole trace read) each
    round (t-GH-769). A view that cannot be read draws nothing; the pane keeps
    its last drawing until the next drawing succeeds.
    """
    return "dev-org status --watch"


def _record_session_start(
    start: dict[str, object],
    durable: Callable[[dict[str, object]], None] | None = None,
) -> None:
    """Record a delivery start so reconciliation and the durable log can see it.

    The delivery's own context (issue, attempt, engine, model) is written as a
    ``session.started`` event line before the engine begins. It feeds both the
    recovery trace and the durable store (the authoritative event sink), so a
    fresh ``follow`` reads it from the durable without a ``reconstruct`` and a
    later explicit ``tmux --apply`` still seeds a pane even from an otherwise
    empty store (t-GH-619). ``durable`` is an optional already-built durable
    appender shared with the engine and the delivery sink; when omitted the
    start builds its own best-effort one. Best-effort: a write failure never
    stops the delivery.
    """
    trace = CONFIG_DIR / "follow.jsonl"
    durable = _durable_event_sink() if durable is None else durable
    node_id = str(start.get("node") or "")
    record: dict[str, object] = {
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
            # A model nobody recorded is unknown, never a word like "default"
            # that reads as a real choice (LOG-R6, DEL-R41).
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
        return
    if durable is not None:
        try:
            durable(record)
        except Exception:  # noqa: BLE001 - a durable-log write never stops the delivery
            return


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


def _pinned_code() -> str | None:
    """The pinned dev-org commit the deliveries run, or None when unpinned (t-GH-852).

    Reads the operator's ``pin`` file (a bare commit SHA, one line). An absent,
    empty, or unreadable file yields ``None``: the caller then treats the
    running checkout's own HEAD as the version, which is the behaviour the pin
    replaces. The value is returned verbatim; validating that it exists on the
    remote is the night watch's job, never a guess here.
    """
    try:
        value = PIN_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value or None


def _write_pinned_code(sha: str) -> None:
    """Record ``sha`` as the delivery pin, atomically (t-GH-852).

    The night watch calls this after a trial delivery on the new commit opened
    a pull request whose checks passed. The write is atomic (temp file then
    rename) so a crash mid-write never leaves a half line the loop or the watch
    reads as a bad pin. The parent folder is created on demand.
    """
    PIN_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = PIN_FILE.with_suffix(PIN_FILE.suffix + ".tmp")
    temporary.write_text(sha + "\n", encoding="utf-8")
    temporary.replace(PIN_FILE)


def _pin_decision(pinned: str | None, main: str | None, tried: str | None) -> str:
    """The pin action for one night-watch round, as a literal (t-GH-852).

    The pure core of the pin rules (ADR-DEV-034); the tests and the night watch
    both run it, so they cannot drift. Returns one of:

    - ``"on_pin"`` — ``main`` equals the pinned version, or there is nothing to
      compare against; the rig already runs the known-good code, do nothing.
    - ``"trial"`` — ``main`` is newer than the pin and was not already tried;
      run one trial delivery on it.
    - ``"keep"`` — a trial on exactly this ``main`` already failed; keep the
      old pin and wait for the next change to ``main`` (never loop on the same
      commit).
    """
    if not pinned or not main:
        # A missing pin or main leaves the current checkpoint as the version;
        # nothing new forces a trial (unpinned rigs keep their old behaviour).
        return "keep"
    if main == pinned:
        return "on_pin"
    if tried == main:
        return "keep"
    return "trial"


def _pin_trial_reason(pinned: str | None, main: str | None, outcome: str) -> str:
    """A plain-English reason a trial delivery ended, for the trace (t-GH-852).

    ``outcome`` is ``"passed"`` or ``"failed"``; a failed trial must say why so
    the trace and the morning report carry the reason (AC3). Purely descriptive:
    the decision about what to do next belongs to :func:`_pin_decision`, never
    to the wording here.
    """
    old = pinned or "an unknown pinned commit"
    new = main or "an unknown newer commit"
    if outcome == "passed":
        return f"trial delivery on {new} passed its checks; the delivery pin moves from {old}"
    return f"trial delivery on {new} failed; keeping the delivery pin on {old}"


def _journal_pin_event(event_type: str, payload: dict[str, object]) -> None:
    """Append one pin event to the follow trace, best-effort (t-GH-852).

    A trial outcome (and why it failed) and a pin move land on the same
    ``follow.jsonl`` the loop and deliveries write, so the tilsyn and the
    morning report can say which dev-org version the rig adopted or refused.
    Like every observation write (A28), a write failure never raises: the
    pin's own files are the source of truth, the trace only reports them.
    """
    trace = CONFIG_DIR / "follow.jsonl"
    record: dict[str, object] = {
        "event_type": event_type,
        "task_id": "",
        "title": "delivery pin",
        "source": "dev-org-loop",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": payload,
    }
    try:
        with trace.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
    except OSError:
        return


def _pin_startup_line() -> str:
    """The line the loop names at start: which dev-org version it runs (t-GH-852).

    The pinned commit, or the running checkout's own HEAD when unpinned, as a
    short sha so a human at the console can check the loop is on the code it
    should run (AC1: the loop names the pinned version when it starts).
    """
    pinned = _pinned_code()
    if pinned:
        return pinned[:12]
    root = _checkout_root()
    if root is not None:
        head = _short_sha(root, "HEAD")
        if head:
            return head
    return "unknown-unpinned"


def _load_limits() -> Limits:
    """Read the ``[limits]`` table into concrete :class:`Limits`.

    DEL-R11: every limit lives in the ``[limits]`` table of the settings file,
    an absent line keeps the documented default, and a file that cannot be
    read, an unknown key or a value that does not parse starts nothing. This
    seam owns the read (the composition root's job, ADR-DEV-012) and hands the
    text to the pure :func:`dev_org.core.limits.parse_limits`; an error names
    the file, line and key and propagates as :class:`LimitsError` for the
    caller to print and exit 1.

    A settings file that is *absent* is not a refusal: with no file there is
    no ``[limits]`` table, so every line keeps its default (DEL-R11's absent
    line). A file that exists but cannot be read — permissions, a directory —
    is a :class:`LimitsError`, exactly AC2's "a file that cannot be read".
    """
    try:
        text = PROJECT_SETTINGS_FILE.read_text(encoding="utf-8")
    except FileNotFoundError:
        return limits_parse_limits("", file=str(PROJECT_SETTINGS_FILE))
    except OSError as error:
        key = "the settings file"
        reason = f"cannot be read: {error}"
        raise LimitsError(key, reason, file=str(PROJECT_SETTINGS_FILE)) from error
    return limits_parse_limits(text, file=str(PROJECT_SETTINGS_FILE))


def _scratch_dir() -> pathlib.Path:
    """The work folder each delivery attempt keeps its scratch in (t-GH-823).

    The ``[project] scratch_dir`` line of the settings names it; without one,
    the default is the state folder's ``work/scratch`` of
    :func:`dev_org.state.forms.scratch_dir`. Either way it is on disk, never
    in ``/tmp`` (which lives in memory on the rig and filled up on 14
    December, breaking every delivery's local checks). The composition root
    owns the read; the folder is passed to whoever makes an attempt's engine
    or checks so they never pick a temporary folder of their own.
    """
    raw = _project_settings().get("scratch_dir")
    if isinstance(raw, str) and raw.strip():
        return pathlib.Path(raw).expanduser()
    return forms.scratch_dir()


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


#: The one engine a delivery may run on, other than the OpenCode default
#: (t-GH-284). ``claude-code`` delivers through the unmodified Claude Code
#: CLI adapter; choosing which engine runs a task is OD-BOARD-5 (out of
#: scope here — ``--engine`` names it for one run only).
_ENGINES: tuple[str, ...] = ("opencode", "claude-code")


def _engine_setting(args: argparse.Namespace) -> str:
    """The engine a one-shot delivery runs on: ``--engine`` or the default.

    ``--engine`` overrides the engine for one run only; ``opencode`` is the
    default, so a delivery that names nothing keeps today's behaviour. An
    unknown value is refused where the delivery validates it, never silently
    falls back to OpenCode.
    """
    return getattr(args, "engine", "opencode") or "opencode"


# -- The loop's engine per issue (t-GH-941) -----------------------------------
#
# The inexpensive configured engine does most of the work; Claude Code takes
# what it cannot. The loop chooses per issue, on evidence only: the operator's
# label, or the configured engine's own last attempt that ended unfinished.
# Claude Code runs on the operator's subscription, so its attempts per day are
# capped by the settings, and at the cap the configured engine runs instead.

#: The label by which the operator sends an issue to Claude Code directly.
ENGINE_LABEL_CLAUDE_CODE = "engine:claude-code"

#: The outcomes that mean an attempt ended unfinished on its own work: out of
#: time (``partial``) or with criteria or checks unmet (``failed``). Anything
#: else the ledger holds (``fault``) is a fault shared with other deliveries,
#: such as a refusal before the engine started, and never counts as evidence.
_UNFINISHED_OUTCOMES: frozenset[str] = frozenset({"partial", "failed"})

#: The Claude Code attempts per day when the settings name no cap of their own.
DEFAULT_CLAUDE_CODE_ATTEMPTS_PER_DAY = 3


@dataclass(frozen=True)
class EngineChoice:
    """The engine the loop runs an issue's next attempt on, and why."""

    engine: str
    why: str


def choose_engine(
    *,
    labels: Iterable[str],
    configured: str,
    attempts: Sequence[Mapping[str, object]],
    claude_today: int,
    claude_cap: int,
) -> EngineChoice:
    """Choose the engine for an issue's next attempt, on evidence (t-GH-941).

    ``attempts`` is this issue's ledger, oldest first; a shared fault is
    skipped, so it neither sends the issue on nor resets earlier evidence.
    ``claude_today`` counts today's Claude Code attempts across all issues.
    """
    claude = "claude-code"
    if configured == claude:
        return EngineChoice(claude, "Claude Code is the configured engine")
    reason = ""
    if ENGINE_LABEL_CLAUDE_CODE in set(labels):
        reason = f"the issue is labelled {ENGINE_LABEL_CLAUDE_CODE}"
    else:
        counted = [entry for entry in attempts if entry.get("outcome") != "fault"]
        last = counted[-1] if counted else None
        unfinished = last is not None and last.get("outcome") in _UNFINISHED_OUTCOMES
        if last is not None and unfinished and last.get("engine") == configured:
            ended = "ran out of time" if last.get("outcome") == "partial" else "left criteria unmet"
            reason = f"the last {configured} attempt {ended}"
    if not reason:
        return EngineChoice(configured, f"{configured} is the configured engine and nothing asks for another")
    if claude_today >= claude_cap:
        return EngineChoice(
            configured,
            f"{reason}, but Claude Code is at its cap of {claude_cap} attempts today, so {configured} runs",
        )
    return EngineChoice(claude, reason)


def _engine_attempts_ledger() -> pathlib.Path:
    """Where each loop attempt's engine and ending is kept, in the state folder."""
    return forms.state_dir() / "engine-attempts.jsonl"


def _read_engine_attempts(path: pathlib.Path) -> list[dict[str, object]]:
    """Every recorded attempt, oldest first; an unreadable line is skipped."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    entries: list[dict[str, object]] = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries


def record_engine_attempt(path: pathlib.Path, *, issue: str, engine: str, outcome: str, day: str) -> None:
    """Append one attempt's engine and ending to the ledger; best effort."""
    record = {"issue": issue, "engine": engine, "outcome": outcome, "day": day}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
    except OSError:
        return


def attempt_ending(result: object) -> str:
    """The ledger's word for how a delivery ended, from what the runner returned.

    A result dict carries the attempt's own outcome; anything else (an exit
    code from a refusal, a lost checkout, a missing key) is a shared fault.
    """
    if isinstance(result, dict):
        outcome = str(result.get("outcome") or "")
        if outcome in _UNFINISHED_OUTCOMES or outcome == "complete":
            return outcome
    return "fault"


def _configured_engine(args: argparse.Namespace) -> str:
    """The loop's configured engine: ``--engine``, the settings' ``engine``, or OpenCode."""
    named = getattr(args, "engine", None) or _project_settings().get("engine")
    return named.strip() if isinstance(named, str) and named.strip() else "opencode"


def _claude_code_attempts_per_day() -> int:
    """The settings' ``[claude_code] attempts_per_day`` cap, or the default."""
    value = _claude_code_settings().get("attempts_per_day")
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return DEFAULT_CLAUDE_CODE_ATTEMPTS_PER_DAY
    try:
        return max(int(value), 0)
    except ValueError:
        return DEFAULT_CLAUDE_CODE_ATTEMPTS_PER_DAY


def loop_engine_choice(  # noqa: PLR0913 - the issue's facts and the ledger's, keyword-only
    *,
    issue: str,
    labels: Iterable[str],
    configured: str,
    ledger: pathlib.Path,
    cap: int,
    today: str,
) -> EngineChoice:
    """The engine for an issue's next loop attempt, read from the ledger."""
    entries = _read_engine_attempts(ledger)
    claude_today = sum(1 for e in entries if e.get("engine") == "claude-code" and e.get("day") == today)
    return choose_engine(
        labels=labels,
        configured=configured,
        attempts=[e for e in entries if str(e.get("issue")) == issue],
        claude_today=claude_today,
        claude_cap=cap,
    )


def _platform_key_name(model: str | None) -> str | None:
    """The engine platform key's name in keys.env, from a model's provider.

    A model names its engine platform as the part before the first ``/``:
    ``engy/deepseek-v4-flash-0731`` reads the ``ENGY_API_KEY`` line of
    dev-org's own ``keys.env`` (ADR-DEV-025, the convention Roy's projects
    already use for ``CHUTES_API_KEY``, ``TARGON_API_KEY`` and
    ``ENGY_API_KEY``). A model with no provider (``deepseek-v4-flash``)
    names no key, so the delivery is refused rather than left to fall back
    to an ambient credential.
    """
    if not model or "/" not in model:
        return None
    provider, _, _ = model.partition("/")
    provider = provider.strip()
    if not provider:
        return None
    token = re.sub(r"[^A-Za-z0-9]+", "_", provider).upper()
    return f"{token}_API_KEY"


@dataclass(frozen=True)
class EngineKey:
    """The settings' engine platform key, or the finding when it is not usable.

    ``name`` is the key's name in ``keys.env`` (for example ``ENGY_API_KEY``);
    ``value`` is the key itself, or None when it is not usable; ``reason``
    says why it is not usable (``missing``, ``empty``, ``unreadable``, or the
    model naming no platform) and is None when the key is in place. The value
    is never printed or logged: a row or refusal names the key's name and its
    file, never its value (CLI-R24).
    """

    name: str
    value: str | None = None
    reason: str | None = None


def _resolve_engine_key(model: str | None) -> EngineKey | None:
    """The settings' engine platform key for a model, or None when unnamed.

    None when the model names no provider: there is no key to name, and the
    model's own finding owns that (DEL-R41). Otherwise an :class:`EngineKey`
    whose ``value`` is set when the key is usable and whose ``reason`` names
    why it is not when it is not. The file is dev-org's own ``keys.env``, so
    a delivery never depends on the ambient environment or on opencode's
    ``auth.json`` (ADR-DEV-025, t-GH-436).
    """
    name = _platform_key_name(model)
    if name is None:
        return None
    try:
        lines = KEYS_FILE.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        return EngineKey(name=name, reason=f"{KEYS_FILE} cannot be read: {error}")
    for line in lines:
        if line.startswith(f"{name}="):
            value = line.split("=", 1)[1].strip()
            if value:
                return EngineKey(name=name, value=value)
            return EngineKey(name=name, reason=f"{name} is empty in {KEYS_FILE}")
    return EngineKey(name=name, reason=f"{name} is missing from {KEYS_FILE}")


def _engine_env(model: str | None) -> dict[str, str]:
    """The environment the settings add to a spawned engine session.

    Exactly the settings' platform key when it is usable, else empty — never
    an ambient ``OPENAI_API_KEY`` (ADR-DEV-025): a delivery's session is
    authenticated by the key the settings name, not by whatever the caller's
    environment happened to carry.
    """
    key = _resolve_engine_key(model)
    if key is None or key.value is None:
        return {}
    return {key.name: key.value}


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
        dsn = os.environ.get("DEVORG_PG_DSN", DEFAULT_HUB_DSN)
        conn = psycopg.connect(dsn)
        return PostgresOperationJournal(store=PostgresStore(conn))
    except Exception:  # noqa: BLE001 - no durable lease reachable; fall back
        return OperationJournal()


#: How long a delivery's claim holds: the durable lease's own lifetime, after
#: which the store lets another run take the issue over (issue #253).
CLAIM_TTL = timedelta(hours=1)
#: The ending written for an attempt that died without writing its own (GH-990).
DIED_NO_ENDING = "died, no ending recorded"


def attempt_claim_live(attempt: Attempt, now: datetime) -> bool:
    """Whether the claim an attempt took when it started still holds."""
    return now - attempt.started_at < CLAIM_TTL


def attempt_answers(events: list[Event], now: datetime) -> bool:
    """Whether an attempt's session still answers, read from its own events.

    A session answers while its newest lifecycle marker opened it and nothing
    closed it, and it gave a sign of life within one claim's lifetime. A session
    that wrote nothing for a whole claim is not answering.
    """
    opening = {"session.started", "loop.picked"}
    closing = {"session.ended", "loop.delivered", "loop.failed", "delivery.finished", "attempt.died"}
    markers = [event for event in events if event.event_type in opening | closing]
    if not markers:
        return False
    newest_marker = max(markers, key=lambda event: event.occurred_at)
    if newest_marker.event_type not in opening:
        return False
    newest = max(event.occurred_at for event in events)
    return now - newest < CLAIM_TTL


def attempt_running(attempt: Attempt, *, now: datetime, answers: bool) -> bool:
    """Whether an attempt counts as running: claim live and its session answers (GH-990)."""
    return attempt.status == "running" and attempt_claim_live(attempt, now) and answers


def settle_dead_attempt(store: Store, attempt: Attempt, *, now: datetime, answers: bool) -> Attempt:
    """Write an attempt that died without an ending as ended, and return it.

    An attempt the store still calls running, past its claim and with nothing
    alive behind it, is ended as failed with the reason "died, no ending
    recorded". Any other attempt comes back unchanged. The write is
    best-effort: a read-only store still gets the ended copy back, so the view
    shows the truth even when it cannot record it.
    """
    if attempt.status != "running" or attempt_claim_live(attempt, now) or answers:
        return attempt
    ended = attempt.model_copy(update={"status": "failed", "ended_at": now})
    died = Event(
        id=f"ev-died-{attempt.id}",
        event_type="attempt.died",
        organization_id="o-1",
        project_id="p-1",
        task_id=attempt.task_id,
        attempt_id=attempt.id,
        source="dev-org",
        occurred_at=now,
        idempotency_key=f"died-{attempt.id}",
        payload={"reason": DIED_NO_ENDING, "started_at": attempt.started_at.isoformat()},
    )
    with contextlib.suppress(Exception):
        store.save_attempt(ended)
        store.append_event(died)
    return ended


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
    durable = _durable_event_sink()
    if durable is not None:
        try:
            durable(record)
        except Exception:  # noqa: BLE001 - a durable-log write never fails the delivery
            return


def _loop_startup_cleanup() -> None:
    """Remove dead attempts' scratch at loop start and say how much it freed.

    Every delivery attempt keeps its scratch in one work folder under the
    state (t-GH-823 AC2). The loop runs this once, before it starts work: a
    scratch folder left by an attempt whose owner process is gone is removed
    there, and the freed bytes are journaled to the follow trace so the clean-up
    is not a silent erase. Best-effort like every trace write.
    """
    freed = clean_scratch(_scratch_dir())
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


def _run_delivery(  # noqa: C901, PLR0911, PLR0912, PLR0915 - the entry owns every refusal before the run
    args: argparse.Namespace,
    *,
    external_id: str,
    _delivered: Callable[[dict[str, object]], None] | None = None,
) -> int:
    """Shared delivery setup and run; the exit code."""
    # The delivery/merge/publish surface is the operator's hub mandate (issue
    # #211): a session or node context that attempts it is refused before any
    # writing starts, with the mandate reason naming the command and profile.
    _gate_privileged("deliver")
    #: The shared main working copy from which per-delivery worktrees are
    #: created. It is the state folder's clone of the repository (DEL-R28),
    #: never /tmp: on 2026-12-14 a clean-up of /tmp removed the old checkout
    #: and every delivery died before its engine started. --workspace names a
    #: checkout outright (the caller's own tree, left alone by the repair).
    workspace = pathlib.Path(args.workspace) if getattr(args, "workspace", None) else default_workspace()
    #: A delivery creates its worktrees from this checkout, so a checkout that
    #: is missing or broken must not end the delivery (t-GH-848): when the
    #: caller did not name one of its own, the entry clones the shared checkout
    #: again from the repository before anything else runs, and says it did in
    #: the trace. A named --workspace is the caller's own and is never touched.
    if not getattr(args, "workspace", None):
        try:
            recreated = ensure_delivery_workspace(workspace, remote=_delivery_clone_remote(args.repo))
        except DeliveryError as error:
            _journal_delivery_ended(external_id, str(error))
            print(f"dev-org {_verb(args)}: {error}")  # noqa: T201
            return 1
        if recreated:
            _journal_checkout_recreated(external_id, workspace, repo=args.repo)
    #: Each delivery runs in its own git worktree under a durable root outside
    #: /tmp and outside the shared checkout (ADR-DEV-020), so two deliveries
    #: never share a working tree and a delivery survives a reboot.
    worktrees_root = default_worktrees_root()
    # The chosen task x node x model are validated before any lease is acquired
    # or engine session starts: an unknown node or malformed model is a concrete
    # refusal, never a silent fallback to the default (issue #208).
    node_id = getattr(args, "node", None)
    # The engine a one-shot delivery runs on: --engine, else opencode. An
    # unknown engine is a refusal, never a silent fallback (t-GH-284).
    engine_choice = _engine_setting(args)
    if engine_choice not in _ENGINES:
        reason = f"unknown engine {engine_choice!r}; expected one of {', '.join(_ENGINES)}"
        _journal_delivery_ended(external_id, reason)
        print(f"dev-org {_verb(args)}: {reason}")  # noqa: T201
        return 1
    if engine_choice == "claude-code":
        # Claude Code delivers through the operator's own login (A51): it owns
        # its model and credential, so the OpenCode model/key gates below do not
        # apply. A claude-code run is local-only (its remote dispatch is not built).
        if node_id and node_id != "local":
            reason = (
                f"engine {engine_choice!r} runs on the local node only; "
                f"node {node_id!r} is not supported for it"
            )
            _journal_delivery_ended(external_id, reason)
            print(f"dev-org {_verb(args)}: {reason}")  # noqa: T201
            return 1
        chosen_model: str | None = ""
        # The settings' five-hour window budget caps how much of the operator's
        # Claude subscription one window may spend (t-GH-284, AC2); the adapter
        # enforces it from the durable spend ledger.
        claude_budget = _claude_code_budget()
    else:
        explicit_model = getattr(args, "model", None)
        # The model is the operator's --model for this one run, else the project
        # settings' [project] model. There is no third source: the engine's own
        # default never runs a delivery (DEL-R41, OD-BOARD-5). --model changes
        # nothing on disk, so the settings keep their model for the next run.
        chosen_model = explicit_model or _engine_model()
        try:
            _validate_dispatch(node_id or "local", chosen_model)
        except DeliveryError as error:
            _journal_delivery_ended(external_id, str(error))
            print(f"dev-org {_verb(args)}: {error}")  # noqa: T201
            return 1
        if not chosen_model:
            number = external_id.removeprefix("GH-")
            # A missing [project] model is the "project settings" refusal class
            # (t-GH-615): refuse with the diagnosis carried as a
            # DeliveryRefusedError so the loop journals it and the operator sees the
            # why and the next step, not a bare ``loop.failed`` line.
            refusal = DeliveryRefusedError(
                error=f"{external_id} was not delivered: no model is named",
                why=f"[project] model is missing from {PROJECT_SETTINGS_FILE}",
                next=f"add it there, or run dev-org deliver {number} --model <model>",
                external_id=external_id,
            )
            return _refuse_delivery(("error", "why", "next"), refusal)
        # The engine's platform key is the settings' own, never the ambient
        # environment's (ADR-DEV-025, t-GH-436): a delivery whose model names no
        # platform, or whose key is missing, empty, or unreadable, is refused here
        # with one clear error, before any lease is claimed and before any engine
        # session starts. This is the 4.-5.12. night's failure made visible: the
        # engine fell back to a foreign OPENAI_API_KEY silently; today nothing
        # starts until dev-org can name the key it will authenticate with.
        engine_key = _resolve_engine_key(chosen_model)
        if engine_key is None or engine_key.value is None:
            if engine_key is None:
                # A provider-less model is the "model/provider" refusal class
                # (t-GH-615): the diagnosis names the model and the missing
                # provider, and is carried to the trace, not only to stdout.
                refusal = DeliveryRefusedError(
                    error=f"{external_id} was not delivered: the model names no engine platform",
                    why=f"{chosen_model!r} has no provider, so dev-org cannot name an engine key",
                    next=(f"use a provider/model model, or add a key line to {KEYS_FILE}"),
                    external_id=external_id,
                )
            else:
                # A missing, empty, or unreadable engine platform key is the
                # "engine key" refusal class (t-GH-615): the ``why`` names the
                # provider line/file, the ``next`` the exact key line to add. The
                # reason is set whenever the key is unusable (the resolver's
                # contract); the fallback keeps a refusal a full diagnosis.
                refusal = DeliveryRefusedError(
                    error=f"{external_id} was not delivered: no engine key is set",
                    why=engine_key.reason or f"{engine_key.name} is not a usable key in {KEYS_FILE}",
                    next=(
                        f"add {engine_key.name}=<sk-{engine_key.name.removesuffix('_API_KEY').lower()}-...> "
                        f"to {KEYS_FILE}, or run dev-org doctor"
                    ),
                    external_id=external_id,
                )
            return _refuse_delivery(("error", "why", "next"), refusal)
    app_id = _read_key("GITHUB_APP_ID")
    if not app_id or not PEM_FILE.exists():
        names = (("GITHUB_APP_ID", bool(app_id)), (PEM_FILE.name, PEM_FILE.exists()))
        missing = [name for name, present in names if not present]
        _journal_delivery_ended(external_id, f"the GitHub App credential is missing: {', '.join(missing)}")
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
        reason = (
            f"{external_id} is already started by another worker or by an "
            "in-flight delivery; not starting a second one."
        )
        _journal_delivery_ended(external_id, reason)
        print(f"dev-org deliver: {reason}")  # noqa: T201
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
    # The one durable appender for this delivery, shared by the engine, the
    # delivery runner, and the recorded session start, so the whole delivery
    # feeds the authoritative event log on one connection (t-GH-619). It is
    # None when the durable store is unreachable, in which case the trace alone
    # stays the recovery copy.
    durable_sink = _durable_event_sink()
    # The model resolved above is the one an OpenCode session gets: it is handed
    # to the adapter as the engine's own session setting, so the engine never
    # falls back to a model of its own (DEL-R41, issue #151). claude-code runs
    # with the operator's own login and the settings' five-hour window budget
    # instead (t-GH-284), so it skips the OpenCode model and key entirely.
    if engine_choice == "claude-code":
        engine: EngineAdapter = ClaudeCodeAdapter(
            budget_per_window=claude_budget,
            spend_ledger=_claude_spend_ledger(),
        )
    else:
        # The model resolved above is the one the session gets: it is handed to
        # the adapter as the engine's own session setting, so the engine never
        # falls back to a model of its own (DEL-R41, issue #151).
        engine = OpenCodeApcAdapter(
            trace_path=trace,
            event_sink=durable_sink,
            model=chosen_model,
            # The engine's session authenticates with the settings' platform key,
            # never an ambient credential (ADR-DEV-025, t-GH-436). The key was
            # resolved above; the adapter only puts it into the spawned session's
            # environment.
            engine_env=_engine_env(chosen_model),
            # The work folder of DEL-R28 under the state (a ``[project]`` setting),
            # in which the engine process starts and keeps its scratch (t-GH-823):
            # never /tmp, which lives in memory on the rig.
            scratch_root=_scratch_dir(),
        )
    # Named remote-node dispatch (issue #201, ADR-DEV-018): when the caller
    # names a remote node on the delivery verbs, the engine session is routed
    # to that node through a RemoteEngine adapter; ``local`` (the default)
    # leaves the session on this machine. The durable lease above is untouched
    # (it is keyed by the issue, not by a node), so a remote run holds the same
    # single-owner guarantee and is pushed and verified identically. A node that
    # cannot be dispatched (no ssh) makes this a concrete blockage, never a
    # silent local run. claude-code is local-only (refused above), so it never
    # reaches a dispatch.
    if node_id and node_id != "local":
        dispatched = _dispatched_engine(args, delegate=engine, node_id=node_id)
        if dispatched is None:
            journal.release(claim_key)
            _journal_delivery_ended(external_id, f"the delivery could not be dispatched to node {node_id}")
            return 1
        engine = dispatched
    # The host project's own documented gates, run on the delivery branch so
    # the PR body's "how verified" is measured, not claimed. dev-org checks
    # itself with its own check command; the runner runs whatever the caller
    # supplies, so a different project would supply its own gates.
    # The attempt and the local-checks get their time from the settings'
    # ``[limits]`` table (DEL-R11): an unreadable file, an unknown key or a
    # value that does not parse starts nothing and exits 1 (AC2).
    try:
        _limits = _load_limits()
    except LimitsError as error:
        _journal_delivery_ended(external_id, str(error))
        print(f"dev-org {_verb(args)}: {error}")  # noqa: T201
        return 1
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=engine,
        engine_name=engine_choice,
        model=chosen_model,
        engine_budget_s=_limits.attempt_time_s,
        verify_budget_s=_limits.local_checks_time_s,
        # The checks' last measured time is withheld from the engine, so its
        # session ends in time for the checks to run (t-GH-931).
        last_check_time_s=_last_check_time(CONFIG_DIR / "follow.jsonl"),
        verify_commands=(DELIVERY_VERIFY_COMMAND,),
        worktrees_root=worktrees_root,
        event_sink=_delivery_event_sink(durable=durable_sink),
        # The work folder of DEL-R28 under the state (a ``[project]`` setting):
        # the checks write TMPDIR there, and never to /tmp (t-GH-823).
        scratch_root=_scratch_dir(),
        # The operator's GitHub login is the owner of this repository: a
        # request-for-changes review by that login amends the next attempt so
        # the engine answers the operator on the same branch (GIT-R28).
        operator_login=args.repo.split("/")[0],
    )
    # Surface the delivery as a devorg- tmux session before it starts. The
    # starting delivery's own context (issue, attempt, engine, model) is
    # recorded first, so reconciliation is driven by that recorded session
    # start and a cold start (empty trace, fresh socket) still gets its
    # session. Best-effort; never blocks the delivery.
    task_id = f"t-{external_id}"
    engine_name = engine_choice if engine_choice == "claude-code" else getattr(engine, "engine_name", "acp")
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
    if durable_sink is not None:
        _record_session_start(start, durable=durable_sink)
    else:
        _record_session_start(start)
    _apply_tmux_view(start=start)
    try:
        result = runner.deliver(external_id=external_id, attempt_id=attempt_id)
    except DeliveryError as error:
        # The delivery failed; release this run's own claim so the issue stays
        # retryable on the board (a genuine retry, not a concurrent duplicate).
        journal.release(claim_key)
        cause = str(error)
        # The runner itself writes the one ``delivery.ended`` event on this path
        # (t-GH-851), so the reason reaches follow and the watch even when the
        # delivery process's own stdout was lost; nothing extra is journaled here
        # to avoid a second ending line. Only the operator's shell output follows.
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
        # another worker" (issue #190). Release, surface, and fail. The runner
        # wrote ``delivery.ended`` for this end, so the trace keeps it past the
        # stdout log; only the operator's line follows here.
        journal.release(claim_key)
        print(f"dev-org deliver: {error}")  # noqa: T201
        return 1
    print(f"dev-org deliver: {result['external_id']} -> PR #{result['pr']} on {result['branch']}")  # noqa: T201
    if result.get("draft"):
        # An unfinished attempt ends as a draft that is closed at once, and its
        # issue stays open for the next attempt. Holding the claim would refuse
        # that attempt for the lease's whole hour as "already started by another
        # worker", as it did for #868 and #778 on 15 December (t-GH-950).
        journal.release(claim_key)
    if _delivered is not None:
        _delivered(result)
    return 0


def _run_delivery_followed(args: argparse.Namespace, *, external_id: str) -> int:
    """``dev-org deliver <issue> --wait``: the delivery, followed to its end.

    The delivery runs as :func:`_run_delivery` does; while it runs this
    prints what ``dev-org log <issue> --follow`` prints — every new event for
    the issue as it reaches the log store — until the attempt ends. When the
    delivery cannot run on the hub (no model, no engine, an unreachable
    board) it is refused before anything starts, and nothing is followed.
    """
    number = external_id.removeprefix("GH-")
    try:
        the_number = int(number)
    except ValueError:
        the_number = None
    store = log_store()
    seen = {record.seq for record in _issue_records(store, the_number)}
    ran: list[int] = [0]

    def deliver() -> None:
        try:
            ran[0] = _run_delivery(args, external_id=external_id)
        except DeliveryRefusedError as refusal:
            ran[0] = _refused_exit(refusal)

    worker = threading.Thread(target=deliver, name=f"deliver-follow-{external_id}", daemon=True)
    worker.start()
    while worker.is_alive():
        for record in _issue_records(store, the_number):
            if record.seq is not None and record.seq not in seen:
                seen.add(record.seq)
                cli_shell.result(str(record))
        time.sleep(0.5)
    worker.join()
    for record in _issue_records(store, the_number):
        if record.seq is not None and record.seq not in seen:
            seen.add(record.seq)
            cli_shell.result(str(record))
    return ran[0]


def _issue_records(store: FileLogStore, number: int | None) -> list[LogRecord]:
    """An issue's log records, newest last, with no store when no issue is named."""
    if number is None:
        return []
    try:
        records = store.read_all()
    except Exception:  # noqa: BLE001 - a log that cannot be read is no follow
        return []
    return [record for record in records if record.issue == number]


# -- the GEN-R44 seams: one look with the board folder, the scripted engine,
# -- the GitHub folder and the clock (CLI-R39, BOARD-R27)


def _seam_state_dir() -> pathlib.Path:
    """The state folder of DEL-R28 (``forms.state_dir``, the one form)."""
    return forms.state_dir()


def _utc_ts(moment: datetime) -> str:
    """One moment as the record's UTC time form, ``YYYY-MM-DDTHH:MM:SSZ``."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _duration_s(started_iso: str, until: datetime) -> int:
    """Whole seconds from a stored start to a moment; 0 when it cannot be read."""
    try:
        started = datetime.fromisoformat(started_iso)
    except ValueError:
        return 0
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    return max(0, int((until - started).total_seconds()))


def _load_attempts(state_dir: pathlib.Path) -> dict[str, dict[str, Any]]:
    """The deliveries this state folder says are in flight, by issue number."""
    path = state_dir / "attempts.json"
    if not path.is_file():
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _save_attempts(state_dir: pathlib.Path, attempts: dict[str, dict[str, Any]]) -> None:
    """Write the in-flight deliveries back; the next look goes on from them."""
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / "attempts.json"
    text = json.dumps(attempts, indent=2, sort_keys=True, ensure_ascii=True)
    path.write_text(text + "\n", encoding="utf-8")


#: The branch slug's longest run of whole words (GIT-R1).
_SLUG_MAX = 30

#: One attempt's engine time (the story's 30 minutes).
_ATTEMPT_MINUTES = 30


def _branch_slug(text: str) -> str:
    """The issue's branch slug (GIT-R1): whole words that fit in 30 characters."""
    slug = "-".join(part for part in text.lower().split() if part)
    cleaned = _HYPHENS.sub("-", slug).strip("-")
    words = cleaned.split("-") if cleaned else []
    kept: list[str] = []
    length = 0
    for word in words:
        extra = len(word) + (1 if kept else 0)
        if length + extra > _SLUG_MAX:
            break
        kept.append(word)
        length += extra
    if not kept and words:
        return words[0][:_SLUG_MAX]
    return "-".join(kept) if kept else "issue"


_HYPHENS = re.compile(r"[^a-z0-9]+")
_SHORT_NAME = re.compile(r"^Short name:\s*(.+)$", re.MULTILINE)


#: The created-records file of DEL-R36: one line of JSON per thing dev-org
#: created (its kind, its issue, and what identifies it). It is the proof of
#: ownership: dev-org records each thing before it uses it, and removes a
#: thing only when the record proves dev-org created it.
CREATED_FILENAME = "created.jsonl"


class _CreatedStore:
    """The durable proof of what dev-org created (DEL-R36).

    Each line of ``created.jsonl`` records one thing dev-org made before it
    used it. ``owns`` answers whether the record proves dev-org created a
    thing, so a clean-up removes only what its own record backs (the
    removal table of DEL-R36), and names the rest ``left alone:``.
    """

    def __init__(self, state_dir: pathlib.Path) -> None:
        """Bind the store to the state folder's ``created.jsonl``."""
        self.path = state_dir / CREATED_FILENAME

    def record(self, kind: str, issue: str, identifier: str) -> None:
        """Record one created thing before it is used (DEL-R36)."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = {"kind": kind, "issue": issue, "identifier": identifier}
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, sort_keys=True, ensure_ascii=True) + "\n")

    def owns(self, kind: str, issue: str, identifier: str) -> bool:
        """Whether the record proves dev-org created this thing (DEL-R36)."""
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return False
        for line in raw.splitlines():
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if (
                item.get("kind") == kind
                and item.get("issue") == issue
                and item.get("identifier") == identifier
            ):
                return True
        return False


def _seam_created_store() -> _CreatedStore:
    """The state folder's created-records store for a look (DEL-R36)."""
    return _CreatedStore(_seam_state_dir())


def _delivery_branch_for(number: str, title: str, body: str) -> str:
    """One issue's one branch (GIT-R1/GIT-R2): ``devorg/<n>-<slug>``."""
    short = _SHORT_NAME.search(body)
    text = short.group(1).strip() if short else title
    return f"devorg/{number}-{_branch_slug(text)}"


def _git_bin() -> str:
    """The git executable's absolute path (S607: no partial path)."""
    found = shutil.which("git")
    if not found:
        msg = "git is not installed"
        raise DeliveryError(msg)
    return found


#: The remote's main branch the loop compares its checkout against (t-GH-441).
_MAIN_REF = "origin/main"


def _checkout_root() -> pathlib.Path | None:
    """The git root of the checkout this program runs from, or None.

    The loop's refuse-at-start guard (t-GH-441) compares the checkout it
    runs from with the remote's main branch, so a stale checkout never
    delivers work under rules it no longer has. The checkout is the one the
    running program lives in: the git root that contains this module.
    """
    git = shutil.which("git")
    if git is None:
        return None
    here = pathlib.Path(__file__).resolve().parent
    done = subprocess.run(  # noqa: S603 - git with our own arguments
        [git, "-C", str(here), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if done.returncode != 0:
        return None
    root = done.stdout.strip()
    return pathlib.Path(root) if root else None


def _git_root(root: pathlib.Path) -> pathlib.Path | None:
    """The git toplevel that contains ``root``, or None when it is not in one.

    ``_checkout_root`` finds the running program's checkout; tests point this
    at a temporary repository to prove the comparison without touching the
    operator's live checkout (DEL-R38).
    """
    git = shutil.which("git")
    if git is None:
        return None
    done = subprocess.run(  # noqa: S603 - git with our own arguments
        [git, "-C", str(root), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if done.returncode != 0:
        return None
    toplevel = done.stdout.strip()
    return pathlib.Path(toplevel) if toplevel else None


def _short_sha(root: pathlib.Path, ref: str) -> str | None:
    """A ref's short sha in the checkout, or None when the ref is absent."""
    git = shutil.which("git")
    if git is None:
        return None
    done = subprocess.run(  # noqa: S603 - git with our own arguments
        [git, "-C", str(root), "rev-parse", "--short", ref],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if done.returncode != 0:
        return None
    return done.stdout.strip() or None


def _is_behind(root: pathlib.Path) -> bool | None:
    """Whether the checkout's HEAD is behind ``origin/main``, or None unknown.

    ``HEAD`` is behind when it is an ancestor of ``origin/main`` and the two
    differ: the remote main branch has commits the checkout does not. A
    checkout that is ahead of, or diverged from, ``origin/main`` is not
    ``behind`` — it has its own commits, which a merge would keep.
    """
    git = shutil.which("git")
    if git is None:
        return None
    probe = subprocess.run(  # noqa: S603 - git with our own arguments
        [git, "-C", str(root), "merge-base", "--is-ancestor", "HEAD", _MAIN_REF],
        capture_output=True,
        check=False,
        timeout=30,
    )
    if probe.returncode not in (0, 1):
        return None
    return probe.returncode == 0


def checkout_staleness(root: pathlib.Path | None = None) -> CheckoutStatus | None:
    """Whether the checkout this program runs from is behind ``origin/main``.

    The refuse-at-start guard's probe (t-GH-441): reads the running
    checkout's HEAD and the remote's main branch and reports whether the
    checkout is behind it. ``root`` is the checkout to compare; when None,
    it is the checkout the running program lives in. ``None`` means the
    comparison cannot be made — no git, no checkout root, or no
    ``origin/main`` to compare — and an incomparable checkout is not refused
    (an installed program has no checkout to be behind; DEL-R35 is a later
    slice). The loop compares once at start, so this probe is cheap and
    read-only.
    """
    base = _git_root(root) if root is not None else _checkout_root()
    if base is None:
        return None
    head = _short_sha(base, "HEAD")
    needed = _short_sha(base, _MAIN_REF)
    if head is None or needed is None:
        return None
    ancestor = _is_behind(base)
    if ancestor is None:
        return None
    # An ancestor that is not the same commit is exactly "behind": the remote
    # main branch has commits this checkout does not.
    return CheckoutStatus(head=head, needed=needed, behind=ancestor and head != needed)


def _workspace_has_branch(workspace: pathlib.Path, number: str) -> bool:
    """Whether the working copy holds a delivery branch of one issue."""
    done = subprocess.run(  # noqa: S603 - git with our own arguments
        [_git_bin(), "-C", str(workspace), "branch", "--list", f"devorg/{number}-*"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return bool(done.stdout.strip())


def _seamed_issues(
    board: BoardDirAdapter,
    github: GitHubDirAdapter,
    workspace: pathlib.Path | None,
) -> list[BoardIssue]:
    """The board folder's open issues as the selector sees them.

    A delivery branch in the working copy or an open pull request in the
    GitHub folder is the durable lease (A05): an issue holding either is
    not eligible, so a later look never starts a second delivery for it.
    """
    raws = [raw for raw in board.fetch_changes() if str(raw.get("state") or "OPEN").upper() == "OPEN"]
    open_numbers = {str(raw["external_id"]) for raw in raws}
    issues: list[BoardIssue] = []
    for raw in raws:
        number = str(raw["external_id"])
        title = str(raw.get("title") or "")
        body = str(raw.get("body") or "")
        labels_values = raw.get("labels")
        labels: frozenset[str] = frozenset()
        if isinstance(labels_values, list):
            labels = frozenset(str(label) for label in labels_values)
        # The board folder resolves "## Depends on" the way the real board
        # does: a dependency still open holds the issue, a dependency the
        # folder does not hold open is closed and counts as done.
        dependencies = {
            str(dep): ("open" if str(dep) in open_numbers else "completed")
            for dep in parse_issue(body).depends_on
        }
        branch = _delivery_branch_for(number, title, body)
        issues.append(
            BoardIssue(
                external_id=number,
                title=title,
                labels=labels,
                has_open_pr=github.find_pr(branch=branch) is not None,
                has_branch=workspace is not None and _workspace_has_branch(workspace, number),
                body=body,
                dependencies=dependencies,
            )
        )
    return issues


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
    clock = Clock()
    return _start_once_seamed(args, clock, board_dir, github_dir, script)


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
        on_event=_loop_event_sink(),
        max_concurrent=concurrent,
        measure_delivery=_delivery_work_measure(args.repo),
    )
    chosen = loop.run_once()
    if chosen is None:
        print("dev-org start: no clear eligible issue to deliver right now.")  # noqa: T201
        return 0
    return 0


def _start_once_seamed(
    args: argparse.Namespace,
    clock: Clock,
    board_dir: str,
    github_dir: str,
    script: str,
) -> int:
    """One look through the seams: the story's whole, end to end (BOARD-R27)."""
    now = clock.now()
    state_dir = _seam_state_dir()
    board = BoardDirAdapter(board_dir, clock)
    github = GitHubDirAdapter(github_dir, clock)
    engine = ScriptedEngine(script, clock)
    log_place = os.environ.get("DEVORG_LOG_DIR", "").strip() or str(state_dir / "log")
    log = FileLogStore(log_place, clock=clock.now)
    project = board.project_name() or "example/shop"
    workspace = pathlib.Path(args.workspace).expanduser() if getattr(args, "workspace", None) else None
    attempts = _load_attempts(state_dir)
    created = _seam_created_store()
    found: list[str] = []

    def emit(  # noqa: PLR0913 - one argument per record field the writer sets
        event_type: str,
        payload: dict[str, object],
        *,
        issue: int | None = None,
        attempt: int | None = None,
        at: datetime | None = None,
        claimed: tuple[str, ...] = (),
        source: str = "dev-org",
        text: str = "",
        details: tuple[str, ...] = (),
        ids: dict[str, str | None] | None = None,
    ) -> None:
        record = make_record(
            event_type,
            project,
            payload,
            issue=issue,
            attempt=attempt,
            occurred_at=at if at is not None else now,
            claimed=claimed,
            source=source,
            text=text,
            details=details,
            ids=ids,
        )
        log.append(record)

    def advance_all() -> None:
        for number in sorted(attempts, key=lambda n: int(n) if str(n).isdigit() else 0):
            state = attempts[number]
            if state.get("phase") == "done":
                continue
            try:
                _advance_attempt(
                    number,
                    state,
                    board=board,
                    github=github,
                    engine=engine,
                    workspace=workspace,
                    now=now,
                    emit=emit,
                    found=found,
                    created=created,
                )
            except (ScriptError, BoardDirError, GitHubDirError, DeliveryError) as error:
                print(f"dev-org start: #{number} stopped: {error}")  # noqa: T201

    def deliver(issue: BoardIssue) -> object:
        _start_attempt(
            issue,
            board=board,
            engine=engine,
            workspace=workspace,
            now=now,
            attempts=attempts,
            emit=emit,
            found=found,
            created=created,
        )
        return f"started {issue.external_id}"

    loop = BoardLoop(fetch=lambda: _seamed_issues(board, github, workspace), deliver=deliver)
    try:
        loop.run_look(advance=advance_all)
    except DeliveryError as error:
        print(f"dev-org start: the look stopped: {error}")  # noqa: T201
        return 1
    finally:
        # The state the look left is what the next call with a later clock
        # goes on from (GEN-R44): it is saved whatever the look did.
        _save_attempts(state_dir, attempts)

    print("dev-org start: the loop looked once and stopped")  # noqa: T201
    for line in found:
        print(f"  {line}")  # noqa: T201
    if not found:
        print("  nothing was due; no clear eligible issue")  # noqa: T201
    return 0


def _start_attempt(  # noqa: PLR0913 - the delivery bindings plus the log writer and the look's lines
    issue: BoardIssue,
    *,
    board: BoardDirAdapter,
    engine: ScriptedEngine,
    workspace: pathlib.Path | None,
    now: datetime,
    attempts: dict[str, dict[str, Any]],
    emit: Callable[..., None],
    found: list[str],
    created: _CreatedStore,
) -> None:
    """Start one attempt: the branch, the log's first lines, the card's move."""
    number = issue.external_id
    if workspace is None:
        msg = f"#{number} needs a working copy; give --workspace"
        raise DeliveryError(msg)
    branch = _delivery_branch_for(number, issue.title, issue.body)
    made = subprocess.run(  # noqa: S603 - git with our own arguments
        [_git_bin(), "-C", str(workspace), "checkout", "-b", branch, "main"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if made.returncode != 0 and "already exists" not in made.stderr:
        msg = f"the delivery branch cannot be made: {made.stderr.strip()[-200:]}"
        raise DeliveryError(msg)
    # DEL-R36: record the branch before it is used, so a clean-up may remove
    # it later only when the record proves dev-org created it.
    created.record("local-branch", number, branch)
    # GIT-R9: every commit the engine makes in this tree is authored and
    # committed by dev-org's GitHub identity, whatever the host or the repo
    # has configured. Configured repo-locally on the workspace before the
    # engine runs, so a delivery never publishes a commit under the operator's
    # login or a fixture's test identity.
    name, email = delivery_identity()
    for setting, value in (("user.name", name), ("user.email", email)):
        made = subprocess.run(  # noqa: S603 - git with our own arguments
            [_git_bin(), "-C", str(workspace), "config", setting, value],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if made.returncode != 0:
            msg = f"the delivery identity cannot be set: {made.stderr.strip()[-200:]}"
            raise DeliveryError(msg)
    attempt_id = f"a-t-GH-{number}-{uuid.uuid4().hex[:12]}"
    priority = 9
    for label in issue.labels:
        if label.startswith("prio:"):
            try:
                priority = int(label.removeprefix("prio:"))
            except ValueError:
                priority = 9
    emit(
        "delivery.picked",
        {"title": issue.title, "priority": priority, "reason": "highest_priority"},
        issue=int(number),
        at=now,
        text=issue.title,
        details=(f"why: priority {priority}, ready, depends on nothing open",),
    )
    emit(
        "delivery.started",
        {
            "engine": engine.engine_name,
            "model": None,
            "node": "local",
            "branch": branch,
            "of": 3,
            "failures": 0,
            "ends_by": _utc_ts(now + timedelta(minutes=_ATTEMPT_MINUTES)),
            "kept": None,
        },
        issue=int(number),
        attempt=1,
        at=now,
        text=f"attempt 1: {engine.engine_name}, local",
        ids={"attempt": attempt_id},
    )
    board.write_card(int(number), "Running", f"● running since {now:%H:%M}, attempt 1")
    attempts[number] = {
        "attempt": 1,
        "phase": "engine",
        "played": 0,
        "branch": branch,
        "title": issue.title,
        "pr": None,
        "started_at": _utc_ts(now),
        "attempt_id": attempt_id,
        "commits": 0,
        "used": None,
    }
    found.append(f"#{number} picked: {issue.title}")
    found.append(f"#{number} started: attempt 1 on {branch}")


def _advance_attempt(  # noqa: PLR0913 - the delivery bindings plus the log writer and the look's lines
    number: str,
    state: dict[str, Any],
    *,
    board: BoardDirAdapter,
    github: GitHubDirAdapter,
    engine: ScriptedEngine,
    workspace: pathlib.Path | None,
    now: datetime,
    emit: Callable[..., None],
    found: list[str],
    created: _CreatedStore,
) -> None:
    """Move one in-flight delivery as far as the clock allows."""
    phase = state.get("phase")
    if phase == "engine":
        _advance_engine(
            number,
            state,
            engine=engine,
            github=github,
            workspace=workspace,
            now=now,
            emit=emit,
            found=found,
            created=created,
        )
    elif phase == "checking":
        _advance_checking(
            number,
            state,
            board=board,
            github=github,
            workspace=workspace,
            now=now,
            emit=emit,
            found=found,
            created=created,
        )


def _advance_engine(  # noqa: PLR0913 - the delivery bindings plus the log writer and the look's lines
    number: str,
    state: dict[str, Any],
    *,
    engine: ScriptedEngine,
    github: GitHubDirAdapter,
    workspace: pathlib.Path | None,
    now: datetime,
    emit: Callable[..., None],
    found: list[str],
    created: _CreatedStore,
) -> None:
    """Play the scripted steps due by the clock; finish the attempt when it ended."""
    if workspace is None:
        msg = f"#{number} needs a working copy; give --workspace"
        raise DeliveryError(msg)
    issue = int(number)
    attempt = int(state.get("attempt") or 1)
    played = int(state.get("played") or 0)
    results = engine.play_due(issue, attempt, workspace=workspace, played=played, due_by=now)
    for result in results:
        step = result.step
        if step.do == "edit":
            files = result.files or []
            emit(
                "work.edited",
                {"files": files},
                issue=issue,
                attempt=attempt,
                at=step.at,
                claimed=("files",),
                source="engine",
                text=files[0] if len(files) == 1 else f"{len(files)} files",
            )
            found.append(f"#{number} edited: {', '.join(files) or 'nothing'}")
        elif step.do == "commit":
            state["commits"] = int(state.get("commits") or 0) + 1
            emit(
                "work.committed",
                {
                    "commit": result.commit,
                    "subject": result.subject,
                    "files_changed": result.files_changed,
                    "by": "engine",
                },
                issue=issue,
                attempt=attempt,
                at=step.at,
                text=f"{result.subject} ({result.files_changed} files)",
            )
            found.append(f"#{number} committed: {result.subject}")
        elif step.do == "say":
            emit(
                "operator.said",
                {"text": step.text or "", "session": None},
                issue=issue,
                attempt=attempt,
                at=step.at,
                source="engine",
                text=step.text or "",
            )
        elif step.do == "ask":
            emit(
                "operator.asked",
                {"kind": "question", "asks": step.question or "", "read_first": None, "answer_with": None},
                issue=issue,
                attempt=attempt,
                at=step.at,
                source="engine",
                text=step.question or "",
            )
        elif step.do == "refuse":
            emit(
                "loop.paused",
                {"reason": step.reason or "no_credit", "resumes": None},
                at=now,
                text=step.reason or "no_credit",
            )
        elif step.do == "die":
            emit(
                "delivery.finished",
                {
                    "outcome": "failed",
                    "reason": "engine_died",
                    "duration_s": _duration_s(str(state.get("started_at") or ""), step.at),
                    "used": {"engine_s": None, "tokens": None, "money": None},
                    "kept": None,
                    "next": None,
                },
                issue=issue,
                attempt=attempt,
                at=step.at,
                text="the engine process ended",
            )
            state["phase"] = "done"
        elif step.do == "end":
            duration = _duration_s(str(state.get("started_at") or ""), step.at)
            emit(
                "session.ended",
                {
                    "duration_s": duration,
                    "stop_reason": "finished",
                    "ended_by": "engine",
                    "commits": int(state.get("commits") or 0),
                    "used": step.used,
                },
                issue=issue,
                attempt=attempt,
                at=step.at,
                claimed=("used",),
                text=f"turn ended after {duration}s; {state.get('commits', 0)} commits",
            )
            state["used"] = step.used
            _finish_attempt(
                number,
                state,
                github=github,
                workspace=workspace,
                now=now,
                emit=emit,
                found=found,
                created=created,
            )
        # The step is played whatever comes of the steps after it: the count
        # moves with each one, so a later failure never replays an earlier edit.
        state["played"] = int(state.get("played") or 0) + 1


def _finish_attempt(  # noqa: PLR0913 - the delivery bindings plus the log writer and the look's lines
    number: str,
    state: dict[str, Any],
    *,
    github: GitHubDirAdapter,
    workspace: pathlib.Path | None,
    now: datetime,
    emit: Callable[..., None],
    found: list[str],
    created: _CreatedStore,
) -> None:
    """The attempt ended in time: push the branch and open the pull request."""
    if workspace is None:
        msg = f"#{number} needs a working copy; give --workspace"
        raise DeliveryError(msg)
    issue = int(number)
    branch = str(state.get("branch") or "")
    attempt = int(state.get("attempt") or 1)
    head = github.push(workspace, branch)
    # DEL-R36: the branch now exists on the remote; record it before it is
    # used (the open pull request), so a clean-up may remove it later only
    # when the record proves dev-org created it.
    created.record("remote-branch", number, branch)
    emit(
        "branch.pushed",
        {"branch": branch, "commit": head, "rebased_at": None},
        issue=issue,
        attempt=attempt,
        at=now,
        text=branch,
    )
    pr = github.open_pr(
        branch=branch,
        title=f"#{number} {state.get('title') or branch} (delivered by dev-org)",
        body=f"Delivered by dev-org from the scripted engine. Closes {number}.",
        draft=False,
        labels=(),
    )
    emit(
        "pr.opened",
        {"pr": int(pr), "url": None, "draft": False, "labels": []},
        issue=issue,
        attempt=attempt,
        at=now,
        text=f"#{pr}; waits for checks; no model runs",
    )
    state["phase"] = "checking"
    state["pr"] = pr
    found.append(f"#{number} pushed: {branch}")
    found.append(f"#{number} PR opened: #{pr}")


def _advance_checking(  # noqa: PLR0913 - the delivery bindings plus the log writer and the look's lines
    number: str,
    state: dict[str, Any],
    *,
    board: BoardDirAdapter,
    github: GitHubDirAdapter,
    workspace: pathlib.Path | None,
    now: datetime,
    emit: Callable[..., None],
    found: list[str],
    created: _CreatedStore,
) -> None:
    """A pull request waits for checks: merge it when DEL-R21 holds."""
    issue = int(number)
    attempt = int(state.get("attempt") or 1)
    pr = str(state.get("pr") or "")
    if not pr:
        state["phase"] = "done"
        return
    checks = github.read_checks(pr)
    record = github.read_pr(pr)
    green = bool(checks) and all(
        str(check.get("conclusion") or check.get("state") or check.get("status") or "").upper() == "SUCCESS"
        for check in checks
    )
    failed = [
        str(check.get("name") or check.get("context") or "?")
        for check in checks
        if str(check.get("conclusion") or check.get("state") or check.get("status") or "").upper()
        in ("FAILURE", "FAILED", "ERROR", "TIMED_OUT")
    ]
    complete = not record.get("isDraft")
    labels = record.get("labels")
    held_back = "needs:human" in (set(labels) if isinstance(labels, list) else set())
    protection = github.branch_protection()
    protected_paths = protection.get("protected_paths")
    protected_names = set(protected_paths) if isinstance(protected_paths, list) else set()
    protected = bool(set(github.pr_files(pr)) & protected_names)
    # DEL-R21: merge only when every condition holds at once — complete, at
    # least one check and every check green, not held back for a person, and
    # nothing in a protected class (the loop-not-stopped and up-to-date
    # conditions are decision of the caller, who owns the loop and the clock).
    if green and complete and not protected and not held_back:
        _merge_and_close(
            number,
            state,
            board=board,
            github=github,
            workspace=workspace,
            now=now,
            emit=emit,
            found=found,
            checks=checks,
            issue=issue,
            attempt=attempt,
            pr=pr,
            created=created,
        )
    elif failed and not state.get("checks_failed_written"):
        emit(
            "pr.checks",
            {
                "pr": int(pr),
                "outcome": "failed",
                "passed": len(checks) - len(failed),
                "total": len(checks),
                "duration_s": None,
                "failed": failed,
                "commit": None,
            },
            issue=issue,
            attempt=attempt,
            at=now,
            text=f"PR #{pr}: {len(failed)} test failed ({failed[0]})",
        )
        state["checks_failed_written"] = True


def _merge_and_close(  # noqa: PLR0913 - the delivery bindings plus the log writer, the look's lines and the PR facts
    number: str,
    state: dict[str, Any],
    *,
    board: BoardDirAdapter,
    github: GitHubDirAdapter,
    workspace: pathlib.Path | None,
    now: datetime,
    emit: Callable[..., None],
    found: list[str],
    checks: list[dict[str, object]],
    issue: int,
    attempt: int,
    pr: str,
    created: _CreatedStore,
) -> None:
    """DEL-R21 holds: merge, close, and clean up what the record proves."""
    emit(
        "pr.checks",
        {
            "pr": int(pr),
            "outcome": "passed",
            "passed": len(checks),
            "total": len(checks),
            "duration_s": None,
            "failed": [],
            "commit": None,
        },
        issue=issue,
        attempt=attempt,
        at=now,
        text=f"PR #{pr}: {len(checks)} of {len(checks)}",
    )
    merge_commit = github.merge_pr(pr)
    emit(
        "pr.merged",
        {"pr": int(pr), "merge_commit": merge_commit, "by": "dev-org", "rule": "green_complete_unprotected"},
        issue=issue,
        attempt=attempt,
        at=now,
        text=f"PR #{pr} by dev-org",
        details=("rule: checks green, complete, not protected, not held",),
    )
    board.update_issue(number, {"state": "CLOSED"})
    duration = _duration_s(str(state.get("started_at") or ""), now)
    emit(
        "issue.closed",
        {
            "pr": int(pr),
            "duration_s": duration,
            "attempts": 1,
            "commits": int(state.get("commits") or 0),
            "board_state": "done",
            "used": state.get("used") or {"engine_s": None, "tokens": None, "money": None},
        },
        issue=issue,
        attempt=attempt,
        at=now,
        claimed=("used",),
        text=f"done in {duration}s, 1 attempt; the board shows done",
    )
    board.write_card(issue, "Done", f"✓ done: PR #{pr} merged at {now:%H:%M}")
    removed, left_alone = _clean_up(state, number, github=github, workspace=workspace, created=created)
    emit(
        "cleanup.done",
        {"removed": removed, "left_alone": left_alone, "created_by": "@devorg"},
        issue=issue,
        attempt=attempt,
        at=now,
        text="working copy, local branch, the branch on GitHub",
        details=_left_alone_lines(left_alone),
    )
    state["phase"] = "done"
    found.append(f"#{number} merged: PR #{pr}")
    found.append(f"#{number} closed: the board shows done")


def _left_alone_lines(left_alone: list[dict[str, str]]) -> tuple[str, ...]:
    """The ``cleanup.done`` detail lines: what dev-org chose not to remove."""
    if not left_alone:
        return ()
    return (f"left alone: {', '.join(entry['name'] for entry in left_alone)}",)


def _clean_up(
    state: dict[str, Any],
    number: str,
    *,
    github: GitHubDirAdapter,
    workspace: pathlib.Path | None,
    created: _CreatedStore,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Remove what DEL-R36 lets dev-org remove; say what it did not.

    A thing is removed only when the created-record proves dev-org created
    it and the DEL-R36 removal table allows it (a local branch whose name
    starts with ``devorg/``; a branch on GitHub dev-org pushed). Anything
    the record does not prove is left alone and named. Returns
    ``(removed, left_alone)``; ``cleanup.done`` carries both.
    """
    branch = str(state.get("branch") or "")
    removed: list[dict[str, str]] = []
    left_alone: list[dict[str, str]] = []
    if workspace is not None and branch:
        if created.owns("local-branch", number, branch):
            subprocess.run(  # noqa: S603 - git with our own arguments
                [_git_bin(), "-C", str(workspace), "checkout", "main"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            dropped = subprocess.run(  # noqa: S603 - git with our own arguments
                [_git_bin(), "-C", str(workspace), "branch", "-D", branch],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if dropped.returncode == 0:
                removed.append({"kind": "local_branch", "name": branch})
        else:
            left_alone.append({"kind": "local_branch", "name": branch})
    if branch:
        if created.owns("remote-branch", number, branch):
            github.delete_remote_branch(branch)
            removed.append({"kind": "remote_branch", "name": branch})
        else:
            left_alone.append({"kind": "remote_branch", "name": branch})
    return removed, left_alone


# -- the loop's switches: start, stop, one look, and one issue's stop


#: The loop's durable run-state: whether the loop is ``running`` or ``stopped``
#: since a moment. ``start`` and ``stop`` read and set it, and a look honors
#: it. A missing file means ``running``, so a fresh install is not stopped.
_RUN_STATE_FILE = "loop-state.json"


def _loop_run_state(state_dir: pathlib.Path | None = None) -> tuple[str, str | None]:
    """The loop's run-state and when it last changed, as ``(state, since_iso)``.

    ``state`` is ``"running"`` or ``"stopped"`` (CLI-R26). The file lives in
    the same state folder the looks keep their attempts in, so under the seams
    of GEN-R44 a test owns it. A missing or unreadable file means ``running``
    at no remembered moment, so a fresh install is never stopped.
    """
    directory = state_dir or _seam_state_dir()
    path = directory / _RUN_STATE_FILE
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return "running", None
    state = str(parsed.get("state") or "running")
    since = parsed.get("since")
    return (state, since if isinstance(since, str) else None)


def _set_loop_run_state(state_state: str, state_dir: pathlib.Path | None = None) -> tuple[str, str]:
    """Set the loop's run-state and say when; returns it for reporting.

    Same storage as :func:`_loop_run_state`. The time is the wall-clock at
    the change, so the report names when the operator asked (CLI-R26's
    ``loop stopped at <time>``, CLI-R37's ``stopped by you at <time>``).
    """
    directory = state_dir or _seam_state_dir()
    directory.mkdir(parents=True, exist_ok=True)
    since = datetime.now(UTC).isoformat()
    parsed = {"state": state_state, "since": since}
    (directory / _RUN_STATE_FILE).write_text(
        json.dumps(parsed, indent=2, sort_keys=True, ensure_ascii=True) + "\n", encoding="utf-8"
    )
    return state_state, since


def start_loop(args: argparse.Namespace) -> int:
    """``dev-org start``: take the loop to running and report it (CLI-R26).

    Returns at once and reports the state that now holds. Asking for a state
    that already holds changes nothing (the durable state is already running)
    and exits 0 (DEL-R9). The durable run-state lives in the same state folder
    the looks use, so a later look honors it through the seams of GEN-R44.
    """
    del args
    state, since = _loop_run_state()
    if state == "running" and since is not None:
        print("dev-org start: the loop is already running")  # noqa: T201
        return 0
    _set_loop_run_state("running")
    print("dev-org start: the loop is running")  # noqa: T201
    return 0


def stop_loop(args: argparse.Namespace) -> int:
    """``dev-org stop``: take the loop to stopped and report it (CLI-R26).

    Returns at once and reports the state that now holds. Asking for the
    stopped state when it already holds changes nothing and exits 0 (DEL-R9).
    From the moment ``stop`` is asked the loop is stopped (CLI-R26): a look
    at the board starts nothing new and merges nothing, while an attempt
    already running runs on to its end. The shared ``loop-stop`` marker is
    also written, so a ``work --loop`` of any generation running in the
    foreground obeys the stop at its next boundary too (DEL-R28).
    """
    del args
    state, _ = _loop_run_state()
    if state == "stopped":
        print("dev-org stop: the loop is already stopped")  # noqa: T201
        return 0
    _set_loop_run_state("stopped")
    _consume_loop_stop_request()
    write_loop_stop_request()
    print("dev-org stop: the loop is stopped; nothing new starts and nothing merges")  # noqa: T201
    print("  an attempt already running runs on to its pull request or its end")  # noqa: T201
    print("  dev-org start")  # noqa: T201
    return 0


def write_loop_stop_request() -> None:
    """Write the shared ``loop-stop`` marker naming its author, best-effort (DEL-R28).

    ``dev-org stop`` writes a one-line JSON object whose ``by`` names it, so a
    loop that stops on the marker can say who asked (t-GH-828); a marker that
    cannot be written still cannot stop anything, so the failure is swallowed.
    """
    with contextlib.suppress(OSError):
        _write_stop_marker("dev-org stop")


def _write_stop_marker(by: str) -> dict[str, object]:
    """Write the one-line author marker for a loop-wide stop (t-GH-828).

    The loop reads the marker's ``by`` so ``loop.stopping`` can name who asked;
    the process id, its parent's command, the working directory, and the time
    capture who ran the command, so a stop that once looked like an engine death
    is traced to its own command. Returns the payload so a test or entry can
    inspect it. May raise OSError; callers decide whether to swallow it.
    """
    payload = {
        "by": by,
        "pid": os.getpid(),
        "ppid_cmd": _parent_command(),
        "cwd": str(pathlib.Path.cwd()),
        "at": datetime.now(UTC).isoformat(),
    }
    STOP_MARKER.parent.mkdir(parents=True, exist_ok=True)
    STOP_MARKER.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    return payload


def _parent_command() -> str | None:
    """The command of the requesting process's parent, best-effort.

    ``/proc/<ppid>/comm`` names the parent's command on Linux when readable, so
    the marker records whether the stay came from the operator's shell, a
    delivery folder, or something else. Unreadable elsewhere yields None.
    """
    ppid = os.getppid()
    try:
        return pathlib.Path(f"/proc/{ppid}/comm").read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _consume_loop_stop_request() -> None:
    """Remove the loop-stop marker, best-effort (DEL-R28)."""
    with contextlib.suppress(OSError):
        STOP_MARKER.unlink()


#: The default OpenCode version ``dev-org update`` upgrades to, and the
#: ``--version`` that pins or rolls back to a named version. The engine is
#: upgraded only while dev-org is stopped, so an upgrade never lands under a
#: running delivery (CLI-R47).
_UPDATE_DEFAULT_TARGET = "latest"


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
        count += len(_engine_processes())
    with contextlib.suppress(Exception):  # an unreadable trace is no live session
        session = live_engine_session_from_trace(CONFIG_DIR / "follow.jsonl")
        if session is not None:
            count += 1
    with contextlib.suppress(Exception):  # an unreadable attempts folder is no session
        running = _attempts_running_line()()
        if running is not None:
            count += 1
    return count


def _journal_restart_step(step: str, detail: str) -> None:
    """Append one seen step of a stop/update/start to the follow trace.

    Best-effort, like every trace write: a journal that cannot be written
    never fails the phase it records (the phase already happened). The record
    arrives on the same timeline ``dev-org follow`` reads, so a restarted
    night is observable, and it is shaped like the delivery events so the
    work view assigns it no task.
    """
    trace = CONFIG_DIR / "follow.jsonl"
    try:
        with trace.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "event_type": f"restart.{step}",
                        "task_id": "",
                        "source": "dev-org-restart",
                        "occurred_at": datetime.now(UTC).isoformat(),
                        "payload": {"detail": detail},
                    }
                )
                + "\n"
            )
    except OSError:
        return


def update_engine(args: argparse.Namespace) -> int:
    """``dev-org update``: show or apply an OpenCode upgrade, only while stopped.

    Refuses with a clear message while any dev-org engine session is live
    (``stop first: N sessions running``) and exits 1, changing nothing. Once
    stopped it shows the current OpenCode version and what it would upgrade
    to, and — with ``--apply`` — runs ``opencode upgrade <target>`` (the
    default ``latest``, or the pinned ``--version``), then verifies the new
    version with ``opencode --version``. Without ``--apply`` it only reports,
    so a documented run and a careless invocation never actually upgrade the
    engine (the same safety the ``--dry-run`` the administration table
    mandates gives every other command). A failed upgrade exits 1 and changes
    nothing else. It never touches, kills, or restarts the operator's own
    interactive session.
    """
    target = str(getattr(args, "version", None) or _UPDATE_DEFAULT_TARGET).strip()
    live = live_session_count()
    if live > 0:
        message = f"stop first: {live} session(s) running"
        raise cli_shell.wrong_state(
            message,
            why="an upgrade cannot land under a live delivery engine",
            next_step="dev-org stop && dev-org update",
        )
    engine = shutil.which("opencode")
    if engine is None:
        message = "opencode is not installed (nothing to upgrade)"
        raise cli_shell.failed(
            message,
            next_step="install the opencode engine, then dev-org update",
        )
    before = _opencode_version(engine)
    if not getattr(args, "apply", False):
        print(f"dev-org update: opencode is {before}; would upgrade to {target} (--apply to do it)")  # noqa: T201
        return 0
    print(f"dev-org update: upgrading opencode to {target} (was {before})")  # noqa: T201
    try:
        done = subprocess.run(  # noqa: S603 - opencode with our own literal arguments
            [engine, "upgrade", target], capture_output=True, text=True, check=False, timeout=600
        )
    except OSError as error:
        message = f"opencode upgrade could not run: {error}"
        raise cli_shell.failed(message) from None
    except subprocess.TimeoutExpired as error:
        message = f"opencode upgrade ran past its bound: {error}"
        raise cli_shell.failed(message) from None
    _journal_restart_step("update", f"upgraded opencode to {target}")
    if done.returncode != 0:
        detail = (done.stderr or done.stdout).strip().splitlines()
        message = f"opencode upgrade failed (exit {done.returncode})"
        raise cli_shell.failed(
            message,
            why=detail[-1] if detail else "the upgrade returned a non-zero exit",
            next_step="dev-org doctor",
        )
    after = _opencode_version(engine)
    print(f"dev-org update: verified opencode {after}")  # noqa: T201
    return 0


def _opencode_version(engine: str) -> str:
    """The installed opencode version, or ``unknown`` when it cannot be read.

    Best-effort: an engine whose version the program cannot read is reported
    as ``unknown``, never a failure — the downgrade/upgrade decision needs the
    upgrade's own exit, not a read the command already did.
    """
    try:
        probe = subprocess.run(  # noqa: S603 - opencode with our own literal arguments
            [engine, "--version"], capture_output=True, text=True, check=False, timeout=30
        )
    except OSError, subprocess.TimeoutExpired:
        return "unknown"
    if probe.returncode != 0 or not probe.stdout.strip():
        return "unknown"
    return probe.stdout.strip().splitlines()[0]


#: How long (seconds) a restart waits for dev-org's own engine sessions to
#: drain before it brings the services back up — the bounded stop the manual
#: procedure never had. A delivery that has not finished in this window makes
#: the restart give up and touch nothing (CLI-R47's "once no attempt runs").
#: ``restart --timeout`` overrides it.
_RESTART_DRAIN_SECONDS_DEFAULT = 2 * 3600
#: Seconds between one drain check and the next, while a restart waits.
_RESTART_DRAIN_POLL = 5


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
            age = _age_s(session.get("started_epoch"))
            return f"{task} is running (attempt {attempt}, {age})"
    with contextlib.suppress(Exception):  # an unreadable attempts folder is no detail
        running = _attempts_running_line()()
        if running is not None:
            return f"{running} still runs"
    with contextlib.suppress(Exception):  # an unreadable process table is no detail
        processes = _engine_processes()
        if processes:
            word = "process" if len(processes) == 1 else "processes"
            return f"{len(processes)} engine {word} still live"
    return ""


def _age_s(value: object) -> str:
    """A ``started_epoch`` as a human age, e.g. ``1m 24s``, or ``unknown``."""
    if not isinstance(value, (int, float)):
        return "unknown"
    second = 1
    minute = 60 * second
    hour = 60 * minute
    seconds = max(0, int(time.time() - float(value)))
    if seconds < minute:
        return f"{seconds}s"
    minutes, seconds = divmod(seconds, minute)
    if minutes < hour:
        return f"{minutes}m {seconds}s"
    hours, minutes = divmod(minutes, hour)
    return f"{hours}h {minutes}m"


def _drain_until_clean(
    *,
    bound: int,
    poll: int = _RESTART_DRAIN_POLL,
    now: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[bool, str]:
    """Wait the bounded window for a clean drain; ``(drained, last detail)``.

    Polls the safe-moment check (no live engine session, no live delivery) and
    reports ``not yet — <detail>`` on each still-live check, journaling the
    wait reason, so a restart that has to wait is inspectable. Returns True the
    moment the drain is clean, or False once ``bound`` seconds have passed
    without one — a delivery that will not finish in the window. ``now`` and
    ``sleep`` are injectable so a test can drive the wait without delaying.
    """
    deadline = now() + bound
    while True:
        detail = _live_drain_detail()
        if not detail:
            return True, ""
        print(f"dev-org restart: not yet — {detail}")  # noqa: T201
        _journal_restart_step("drain", f"waiting: {detail}")
        remaining = deadline - now()
        if remaining <= 0:
            return False, detail
        sleep(min(poll, remaining))
        if now() >= deadline:
            return False, detail


def restart(args: argparse.Namespace) -> int:
    """``dev-org restart``: stop, drain, then start (``--update`` between).

    The convenience alias of the three-phase restart the dangerous procedure
    made manual: ``stop`` (take the loop to stopped without ever cutting a
    delivery), then — once every live delivery has drained, waited for with a
    bounded ``not yet`` report — ``start`` (bring the OpenCode services up in
    the now-safe window), and with ``--update`` an ``update`` in the stopped
    window between drain and start. Each phase and each wait reason is printed
    and journaled, so a restart is inspectable. A restart that waits out its
    bound (default 2 h, ``--timeout`` to change it) exits non-zero and touches
    nothing: it has already drained nothing further and starts nothing.
    """
    steps: list[tuple[str, Callable[[], int]]] = [("stop", lambda: stop_loop(args))]
    if getattr(args, "update", False):
        # ``restart --update`` means a real upgrade in the stopped window, so
        # the update phase carries ``--apply`` (plain ``dev-org update`` only
        # reports, to keep a careless call from upgrading the live engine).
        apply_args = _copy_namespace(args, apply=True)
        steps.append(("update", lambda: update_engine(apply_args)))
    steps.append(("start", lambda: start_loop(args)))
    for name, phase in steps:
        print(f"dev-org restart: {name} ...")  # noqa: T201
        code = phase()
        _journal_restart_step(name, "restart phase ran")
        if code != 0:
            return code
        # The drain is the safety of the whole procedure: it separates the
        # stopped window (where an upgrade or a start may land) from any
        # delivery still running, so an upgrade never lands under a live
        # engine and a start never begins one. It runs after ``stop`` (which
        # never cuts a delivery) and before the next phase, whatever it is.
        if name == "stop":
            drained, detail = _drain_until_clean(
                bound=int(float(getattr(args, "timeout", None) or _RESTART_DRAIN_SECONDS_DEFAULT))
            )
            if not drained:
                print(f"dev-org restart: giving up — not clean after the bound ({detail})")  # noqa: T201
                _journal_restart_step("drain", f"timeout: {detail}")
                return 1
            print("dev-org restart: drained; no delivery is live, the services may go up")  # noqa: T201
            _journal_restart_step("drain", "clean")
    print("dev-org restart: stopped, restarted, and ready.")  # noqa: T201
    return 0


def _copy_namespace(source: argparse.Namespace, **overrides: object) -> argparse.Namespace:
    """A copy of an argparse namespace with a few fields overridden.

    ``restart`` composes phases that each read the shared args; a phase that
    needs a different flag (an ``update`` that must ``--apply`` under
    ``restart --update``, where a plain ``dev-org update`` only reports) gets
    its own copy so the shared namespace is never mutated.
    """
    # argparse is a TYPE_CHECKING-only import here; a namespace copy is built
    # from its own dict so no runtime import of argparse is needed.
    return type(source)(**{**vars(source), **overrides})


def stop_issue(args: argparse.Namespace, *, number: int) -> int:
    """``dev-org stop <issue>``: end that issue's running attempt now (CLI-R37).

    The work so far stays on its branch and in its working copy. The issue
    then needs the operator, of the kind ``stopped``, and the loop picks it
    again only after ``dev-org deliver <issue>``. The log writes the attempt's
    end with the reason ``stopped_by_operator``. Exits 0 when an attempt was
    ended, and 1 with ``wrong_state`` when the issue has no running attempt.
    """
    del args
    state_dir = _seam_state_dir()
    attempts = _load_attempts(state_dir)
    key = str(number)
    entry = attempts.get(key)
    if entry is None or str(entry.get("phase") or "") in ("done", "stopped"):
        msg = f"#{number} has no attempt running"
        raise cli_shell.wrong_state(
            msg,
            why="an attempt that is running is what dev-org stop <issue> ends",
            next_step=f"dev-org show {number}",
        )
    return _end_attempt_stopped(number=number, entry=entry, attempts=attempts, state_dir=state_dir)


def _deliver_restart_stopped(number: int) -> None:
    """Take the ``stopped`` hold off an issue, so a look may pick it again.

    ``dev-org deliver <issue>`` (CLI-R37) is the operator's "go on" after a
    ``dev-org stop <issue>``: it clears the stopped phase on the issue's
    state so the loop is allowed to pick it again. Best-effort: an issue
    without a stopped attempt is left as it is, so a real hub delivery on
    the hot path is never delayed by the check.
    """
    state_dir = _seam_state_dir()
    attempts = _load_attempts(state_dir)
    key = str(number)
    entry = attempts.get(key)
    if entry is None or str(entry.get("phase") or "") != "stopped":
        return
    del attempts[key]
    _save_attempts(state_dir, attempts)


def _end_attempt_stopped(
    *,
    number: int,
    entry: dict[str, Any],
    attempts: dict[str, dict[str, Any]],
    state_dir: pathlib.Path,
) -> int:
    """End one running attempt as stopped: keep the work, move the card, log it."""
    clock = Clock()
    now = clock.now()
    board_dir = os.environ.get(BOARD_DIR_ENV, "").strip()
    project = "example/shop"
    log_place = os.environ.get("DEVORG_LOG_DIR", "").strip() or str(state_dir / "log")
    log = FileLogStore(log_place, clock=clock.now)
    if board_dir:
        board = BoardDirAdapter(board_dir, clock)
        try:
            board.write_card(number, "Needs you", f"? stopped by you at {now:%H:%M}")
        except BoardDirError as error:  # the card move is above the run-state; report, don't fail the end
            print(f"dev-org stop: #{number} stopped, but the board could not be written: {error}")  # noqa: T201
    attempt = int(entry.get("attempt") or 1)
    record = make_record(
        "delivery.finished",
        project,
        {
            "outcome": "stopped",
            "reason": "stopped_by_operator",
            "duration_s": _duration_s(str(entry.get("started_at") or ""), now),
            "kept": {"commits": int(entry.get("commits") or 0), "uncommitted_files": 0},
            "next": None,
            "used": {"engine_s": None, "tokens": None, "money": None},
        },
        issue=number,
        attempt=attempt,
        occurred_at=now,
        claimed=("used",),
        source="dev-org",
        text="stopped by the operator; the work stays on its branch",
    )
    try:
        log.append(record)
    except Exception as error:  # noqa: BLE001 - the stop stands even when the log cannot be written
        cli_shell.warning(f"dev-org stop: the log could not record the stop: {error}")
    entry["phase"] = "stopped"
    _save_attempts(state_dir, attempts)
    print(f"dev-org stop: #{number} stopped; the work stays on its branch")  # noqa: T201
    print(f"  needs you: stopped by you at {now:%H:%M}")  # noqa: T201
    print(f"  next: dev-org deliver {number}")  # noqa: T201
    return 0


def _guard_deliverable(number: int, *, repo: str) -> None:
    """The DEL-R33 issue checks a ``dev-org deliver`` makes before any start.

    ``dev-org deliver <issue>`` answers within five seconds because these
    checks come first (CLI-R27): the board is read, and an issue that is not
    clear to deliver is refused with the reason, so nothing starts — no
    lease, no engine session — and the operator is told which command fits
    the state instead (CLI-R28). ``wait_reasons`` names every gate at once
    (a slice not ready, an open dependency, a missing expected-files body),
    so the operator sees the whole reason, not one guess. The hub's own
    checks (doctor rows, a node that answers) stay in :func:`_run_delivery`.
    """
    issues = _fetch_open_issues(repo)
    target = next((issue for issue in issues if issue.external_id == str(number)), None)
    if target is None:
        message = f"#{number} is not on the board"
        raise cli_shell.no_such_issue(
            message,
            why="a delivery starts an issue on this board, and this number is not open here",
            next_step="dev-org status",
        )
    reasons = wait_reasons(target, peers=issues)
    if reasons:
        refused = f"#{number} was refused: {reasons[0]}"
        raise cli_shell.wrong_state(
            refused,
            why="the checks of DEL-R33 must pass before an attempt starts",
            next_step=f"dev-org show {number}",
        )


__all__ = [
    "DEFAULT_HUB_DSN",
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
    "board_stamp",
    "eligible",
    "hub_credentialed",
    "opencode_session_store",
    "psycopg",
    "redact_strict",
    "start_loop",
    "start_once",
    "stop_issue",
    "stop_loop",
    "transcript_entries",
    "transcript_supported",
]


def _claude_code_settings() -> dict[str, object]:
    """The [claude_code] table of the project settings, or empty.

    DEL-E16's place, ~/.config/dev-org/config.toml, names the Claude Code
    delivery's own settings: budget_per_window, the dollars the operator's
    subscription may spend in one five-hour window (t-GH-284, AC2). A missing
    or unreadable file, or a value that is not a positive number, yields no
    budget, so Claude Code runs without a cap, as the settings allow.
    """
    try:
        with PROJECT_SETTINGS_FILE.open("rb") as handle:
            data = tomllib.load(handle)
    except OSError, tomllib.TOMLDecodeError:
        return {}
    section = data.get("claude_code")
    return dict(section) if isinstance(section, dict) else {}


def _claude_code_budget() -> float | None:
    """The claude_code budget_per_window cap, or None when not named.

    A positive number caps each five-hour window's spend in dollars; anything
    else is no cap. The adapter enforces the cap from its own spend ledger, so
    a delivery refuses once the window's recorded cost reaches the budget.
    """
    value = _claude_code_settings().get("budget_per_window")
    # A setting value may be a number or a numeric string; anything else is no cap.
    if not isinstance(value, (str, int, float)):
        return None
    try:
        amount = float(value)
    except ValueError:
        return None
    return amount if amount > 0 else None


def _claude_spend_ledger() -> pathlib.Path:
    """Where the Claude Code window spend is recorded, for the settings' cap.

    Lives in the shared state folder of DEL-R28, not the config folder: a
    spend record is durable state, and an operator who backs up or moves the
    two folders carries the window history too. Each delivery's own cost is
    kept, so the next delivery in the same window can refuse when the cap is
    reached.
    """
    return forms.state_dir() / "claude-code-spend.log"
