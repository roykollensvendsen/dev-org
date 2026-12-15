"""OpenCode and Hermes adapters over the Agent Client Protocol.

The primary adapters for issues #8 and #32, per ADR-DEV-005 and
ADR-DEV-009. They implement the engine-independent ``AgentAdapter`` protocol
(section 4.1) by speaking ACP over stdio: OpenCode as ``opencode acp``,
Hermes as the ``hermes-acp`` server directly.

The ACP surface used here is the stable v1 client surface, verified against
the local engines: initialize, new_session, prompt, cancel, resume_session,
load_session, close, list_sessions. The SDK's ``spawn_agent_process`` starts
the agent subprocess and returns a connection whose snake_case methods
mirror those operations.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import signal
import subprocess as sp
import sys
import tempfile
import time
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from acp.client.connection import Client, InitialSessionConfigOption2, TextContentBlock  # type: ignore[attr-defined]  # SDK does not export these in __all__
from acp.stdio import spawn_agent_process

from dev_org.agents.protocol import (
    Capabilities,
    DeliveryPartialError,
    EngineError,
    ModelUnknownError,
    SessionUsage,
)
from dev_org.agents.session_steer import SessionSteer
from dev_org.agents.test_scope import AFFECTED_TESTS_RULE
from dev_org.state import forms
from dev_org.state.models import Event

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Mapping

    from acp.client.connection import ClientSideConnection

    from dev_org.state.models import Attempt, Checkpoint, Task

#: The pinned engine/adapter version pairs (section 4.1: registered together).
#: OpenCode 2.4.3 fixes the ACP hang that left deliveries idle ("Free usage
#: limit" was a symptom of the old 2.0.29 falling back to free; the hang was
#: the engine not answering its session).
OPENCODE_VERSION = "2.4.3"
HERMES_VERSION = "0.21.3"

#: Conventional-commits subject limit (committed.toml ``subject_length = 72``).
#: A delivery's own commit subject may never exceed it, or the delivery's
#: commits CI check blocks the PR (issue #204).
_SUBJECT_LIMIT = 72

#: The leading conventional-commits type token of a subject ("feat: rest",
#: "revert: rest", "feat(scope)!: rest"). The type stays lowercase; committed's
#: capitalization rule (``subject_capitalized``) applies to the descriptive
#: word after it.
_SUBJECT_TYPE = re.compile(r"^([a-z][\w-]*(?:\([^)]*\))?!?:)(.*)$", re.DOTALL)

#: Words an engine uses when it refuses a model it does not offer. The
#: message must also name a model, so an unrelated "not found" is never
#: read as an unknown model (DEL-R41's clear refusal).
_MODEL_UNKNOWN_MARKERS = (
    "not found",
    "unknown",
    "does not exist",
    "not supported",
    "not available",
    "invalid model",
    "no such model",
)

#: The exact words used to ask the engine once more for a missing report
#: (t-GH-951/t-GH-963). The engine writes the report file into its own
#: workspace and leaves it untracked for the delivery to read and remove.
REPORT_REMINDER: Final = (
    "You have not written the delivery's report yet. Write `.devorg/report.json` "
    'in the workspace now: a JSON object with `"schema": "dev-org.engine-report.v1"`, '
    "`intent` and `changed` (plain English sentences), `weak_points`, and "
    "`criteria` (a map from each acceptance criterion's number to the full "
    "`path::test` name that proves it). Do not commit it, and change nothing else."
)


def _report_written(workspace: str) -> bool:
    """Whether the engine left its report where the delivery reads it (t-GH-951)."""
    return (Path(workspace) / ".devorg" / "report.json").is_file()


#: The grace, in seconds, dev-org gives an engine process group to heed a
#: SIGTERM before it escalates to SIGKILL (GH-879). The engine and everything
#: it started (a ``dev-org check`` it ran, a ``uv`` child) must be gone before
#: the delivery moves on, so a short bounded wait then a hard kill guarantees
#: nothing the engine started outlives its session.
_ENGINE_GROUP_GRACE_S = 2

#: The one-line program that precedes every engine in its own process group.
#: The ACP SDK spawns the engine with no new session of its own, so everything
#: the engine starts would otherwise share dev-org's process group and survive
#: the engine's death. This wrapper calls ``setsid()`` -- making the engine the
#: leader of its own session and process group -- then re-execs the real engine,
#: so dev-org can later end that whole group with one kill (GH-879). It runs
#: ``sys.executable -c <this> <engine> <acp-args>``.
_SETUP_SESSION = "import os,sys; os.setsid(); os.execvp(sys.argv[1], sys.argv[1:])"


class _Client(Client):
    """A minimal ACP client: no-ops for the agent-initiated methods.

    OpenCode's agent may push session updates, permission requests, and
    terminal output toward the client. Issue #8 only drives the agent; these
    arrive but are not yet consumed, so each handler does nothing. The
    signatures mirror ``acp.interfaces.Client`` so mypy accepts the override.
    """

    async def auth_status_update(
        self, state: str, accounts: list[Any] | None = None, **kwargs: Any
    ) -> None: ...
    async def complete_elicitation(self, elicitation_id: str, **kwargs: Any) -> None: ...
    async def create_elicitation(self, message: str, mode: Any, **kwargs: Any) -> Any: ...
    async def create_terminal(
        self,
        session_id: str,
        command: str,
        args: list[str] | None = None,
        env: list[Any] | None = None,
        cwd: str | None = None,
        output_byte_limit: int | None = None,
        **kwargs: Any,
    ) -> Any: ...
    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Handle an extension method call; issue #8 does not use extensions."""
        del method, params
        return {}

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None: ...
    async def kill_terminal(self, session_id: str, terminal_id: str, **kwargs: Any) -> Any: ...
    async def mcp_message(
        self,
        server_id: str,
        request_id: str,
        method: str,
        params: dict[str, Any] | None = None,
        session_id: str | None = None,
        tool_call_id: str | None = None,
        **kwargs: Any,
    ) -> Any: ...
    def on_connect(self, conn: Any) -> None: ...
    async def read_text_file(
        self, session_id: str, path: str, line: int | None = None, limit: int | None = None, **kwargs: Any
    ) -> Any: ...
    async def release_terminal(self, session_id: str, terminal_id: str, **kwargs: Any) -> Any: ...
    async def request_permission(
        self, session_id: str, tool_call: Any, options: list[Any], **kwargs: Any
    ) -> Any: ...
    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None: ...
    async def terminal_output(self, session_id: str, terminal_id: str, **kwargs: Any) -> Any: ...
    async def wait_for_terminal_exit(self, session_id: str, terminal_id: str, **kwargs: Any) -> Any: ...
    async def write_text_file(self, session_id: str, path: str, content: str, **kwargs: Any) -> Any: ...


#: The mark every engine process this program starts carries in its environment:
#: the id of the process that started it. The start-up clean-up stops an engine
#: only when it carries this mark and that starter is gone. An engine somebody
#: else started (the operator's own session in another terminal) has no mark,
#: so it is never ours to stop.
OWNER_ENV = "DEVORG_OWNER_PID"


class AcpAdapter:
    """Talk to any ACP-speaking engine over the Agent Client Protocol.

    One adapter per engine, parameterized by the engine command and its
    optional ACP subcommand: OpenCode runs ``opencode acp``, Hermes runs
    ``hermes-acp`` directly. The engine name is the adapter's own class, so
    the capability report never lies about which engine is behind it.
    """

    #: The engine's name for capability reports and event sources.
    engine_name = "acp"
    #: The pinned engine version for this adapter (section 4.1).
    engine_version = "0.0.0"

    def __init__(
        self,
        *,
        command: str,
        version: str | None = None,
        acp_args: tuple[str, ...] = (),
        trace_path: Path | None = None,
        event_sink: Callable[[dict[str, object]], None] | None = None,
        model: str | None = None,
        engine_env: Mapping[str, str] | None = None,
        scratch_root: Path | None = None,
    ) -> None:
        """Bind the adapter to the engine command, optional ACP args, and version.

        ``trace_path`` is an optional append-only JSONL file: when set, every
        observed progress event is also appended there, so a separate
        ``dev-org follow`` process can read it. It is a temporary observability
        sink, not the authoritative store: issue #90 owns the durable event
        log, and this trace is the stopgap until then. Nothing is ever read
        back through it for decisions.

        ``event_sink`` is an optional callable that receives every observed
        event record so the caller can persist it to the durable log (#90);
        the adapter never names a store, only a sink. A failure in either
        sink never fails the delivery.

        ``model`` is the engine model to use for each new session (for
        example ``engy/deepseek-v4-flash-0731``). It is sent as
        ``config_options`` to ``new_session``; without it, OpenCode falls
        back to its free default, which is the "Free usage limit reached"
        bug. The caller chooses the model; the adapter only passes it.

        ``engine_env`` is the exact environment to hand to the spawned engine
        process, besides the owner mark and the ACP SDK's trimmed base (HOME,
        LOGNAME, PATH, SHELL, TERM, USER). The delivery entry fills it from
        the project settings' platform key (``ENGY_API_KEY=...``, t-GH-436);
        the adapter never reads an ambient credential, so a foreign
        ``OPENAI_API_KEY`` in the caller's environment is never forwarded to
        the session.
        """
        self.command = command
        self.acp_args = acp_args
        self.version = version or self.engine_version
        self.trace_path = trace_path
        self.event_sink = event_sink
        self.model = model
        self.engine_env = dict(engine_env or {})
        #: The work folder (t-GH-823, ``[project] scratch_dir`` under the state
        #: folder) inside which the engine process of each attempt starts and
        #: keeps its scratch — never ``/tmp``, which lives in memory on the rig.
        #: The caller (the composition root) chooses it; the adapter only uses it.
        self.scratch_root = Path(scratch_root) if scratch_root else None
        #: This attempt's own scratch folder under the work folder; created at
        #: start, removed when the attempt ends.
        self._scratch: Path | None = None
        #: The working tree of the attempt this adapter last started (#647):
        #: every engine process spawned for it, a steering prompt included,
        #: runs with that attempt's own dev-org home.
        self._workspace: str | None = None
        #: Observed working-tree progress per task id, recorded while the
        #: adapter waits. follow_run reads this journal; it never fabricates.
        self._progress: dict[str, list[dict[str, object]]] = {}  #: task_id -> snapshots
        #: The run identity of the attempt this adapter is delivering (issue
        #: #193). Set when a delivery/attempt starts; carried on every event
        #: the adapter records so the durable log attributes that attempt's
        #: history to its own run instead of sharing the task's id.
        self._current_attempt_id: str | None = None
        #: The usage one delivery session reported (LOG-R24/R34), read by the
        #: core through :meth:`session_usage` so a session always journals its
        #: record. ``None`` until a session ends and reports its figures (or
        #: is measured to have reported nothing); it is reset each session so
        #: a stale figure from an earlier run never leaks into the next one.
        self._session_usage: SessionUsage | None = None
        #: The monotonic moment a delivery session started, from which the
        #: adapter measures the session's own latency (dev-org's clock, not
        #: the engine's claim).
        self._session_started: float | None = None

    def report_capabilities(self) -> Capabilities:
        """What this ACP engine supports, emulates, or lacks (section 4.1).

        ACP covers start, message delivery, resume, and a normalized event
        stream, so those are reported as supported; usage measurement,
        approval flow, and delegation are unavailable, and the core must
        show unknown usage as unknown, never as zero.
        """
        return Capabilities(
            version=self.version,
            start="supported",
            events="supported",
            interruption="supported",
            approval_flow="unavailable",
            resume="supported",
            delegation="unavailable",
            usage_measurement="unavailable",
            commits_itself="unavailable",  # ACP writes files but leaves committing to a human
            transcript="supported",  # the reader opens this engine's store read-only
        )

    def _engine_environment(self, workspace: str | None = None) -> dict[str, str]:
        """The spawned engine's environment: the owner mark plus the settings' key.

        Only what the settings named enters the child's environment. The ACP
        SDK already trims the environment to a few base variables, and this
        dict adds exactly the settings' platform key — never an ambient
        ``OPENAI_API_KEY``, so a foreign credential in the caller's
        environment cannot leak into the delivery session (ADR-DEV-025,
        t-GH-436).

        With an attempt's working tree (``workspace``, or the one this
        adapter last started), the engine also gets that attempt's own
        dev-org home (#647, ``forms.attempt_sandbox``): a ``dev-org stop``
        or ``dev-org interrupt`` the model runs, or a test it starts, lands
        in the attempt, never in the operator's ``loop-stop`` or
        ``follow.jsonl``. Only dev-org's folders move; the engine's own
        ``XDG_*`` folders, where it keeps its login, are left alone.
        """
        env = {OWNER_ENV: str(os.getpid())}
        tree = workspace or self._workspace
        if tree:
            env.update(forms.attempt_sandbox(tree))
        env.update(self.engine_env)
        # The engine keeps its own scratch in this attempt's folder under the
        # work folder (t-GH-823): ``TMPDIR`` points at it, and the process
        # starts in it, so nothing the engine writes transiently lands in
        # ``/tmp`` (which lives in memory on the rig). The adapter created the
        # folder at start; it removes it when the attempt ends.
        if self._scratch is not None:
            scratch = str(self._scratch)
            env["TMPDIR"] = scratch
            env.setdefault("TMP", scratch)
        # t-GH-688: a delivery engine must never reach the operator's tmux
        # server — on 2026-12-11 a delivery experimenting with tmux commands
        # while the server died helped take the operator's whole session
        # group down. Strip TMUX and give the engine its own throwaway
        # TMUX_TMPDIR, so any ``tmux`` a model runs creates its own isolated
        # server, structurally unable to touch the operator's sessions.
        env.pop("TMUX", None)
        env["TMUX_TMPDIR"] = tempfile.mkdtemp(prefix="dev-org-engine-tmux-")
        # On 2026-12-14 a delivery engine opened pull request #881 itself,
        # through the owner's own GitHub login, outside dev-org's gates. The
        # engine writes code; only dev-org speaks to GitHub. Point the GitHub
        # command line at an empty settings folder and carry no token, so any
        # ``gh`` the model runs is not logged in.
        for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN"):
            env.pop(name, None)
        env["GH_CONFIG_DIR"] = tempfile.mkdtemp(prefix="dev-org-engine-gh-")
        return env

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[ClientSideConnection]:
        """A connected, initialized ACP session with the agent subprocess.

        The engine process runs with the own dev-org home of the attempt
        this adapter last started (#647), and starts in that attempt's own
        scratch folder under the work folder (t-GH-823), never in ``/tmp``.
        It runs in its own process group, and when this connection closes
        (the session ended, or its time ran out) the whole group is ended,
        so nothing the engine started outlives its session (GH-879).
        """
        cwd = self._scratch
        if cwd is None:
            cwd = Path("/tmp/opencode")  # fallback for an older caller with no work folder
        if cwd is not None:
            cwd.mkdir(parents=True, exist_ok=True)
        launch_command, launch_args = self._engine_launch()
        async with spawn_agent_process(
            _Client(),
            launch_command,
            *launch_args,
            env=self._engine_environment(),
            cwd=str(cwd) if cwd is not None else None,
        ) as (
            conn,
            process,
        ):
            await conn.initialize(protocol_version=1)
            try:
                yield conn
            finally:
                # The engine's session is over -- it finished, its time ran
                # out, or it failed. End the whole process group so no child
                # it started (a check it ran, a uv command) is left running.
                self._end_engine_group(process.pid)

    def _engine_launch(self) -> tuple[str, tuple[str, ...]]:
        """The command tuple that spawns the engine in its own process group.

        ``spawn_agent_process`` builds ``create_subprocess_exec(command, *args)``
        with no new session, so the engine would share dev-org's process group.
        This returns ``sys.executable -c <setsid shim> <engine> <acp-args>``: the
        shim calls ``setsid()`` (making the engine a session and process-group
        leader) and then re-execs the real engine on the same stdio, so the
        ACP transport is unchanged and dev-org can end the whole group later.
        """
        return (sys.executable, ("-c", _SETUP_SESSION, self.command, *self.acp_args))

    @staticmethod
    def _end_engine_group(pid: int) -> None:
        """End an engine's process group and everything in it; best-effort.

        The group's leader is the engine itself (a ``setsid`` session leader),
        so its whole group id is its pid; a SIGTERM then, after a short grace,
        a SIGKILL takes every child it started with it. A group already gone
        is fine, so the delivery never fails on this.
        """
        for signal_number in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pid, signal_number)
            except (ProcessLookupError, PermissionError, OSError):
                return  # the group is gone, or not ours to end
            if signal_number == signal.SIGTERM:
                time.sleep(_ENGINE_GROUP_GRACE_S)

    @staticmethod
    def _scratch_name(task_id: str) -> str:
        """The name of one attempt's scratch folder under the work folder.

        The name is the task's lower-cased id with non-alphanumeric runs
        collapsed to a hyphen, so it is a safe folder name on any disk. The
        loop's start-up clean-up (t-GH-823) scans this same root and removes a
        folder whose marker shows its owner is gone, so the name never encodes
        a running state — the owner marker does.
        """
        cleaned = "-".join(part for part in re.split(r"\W+", task_id.lower()) if part)
        return cleaned or "scratch"

    def _make_scratch(self, task: Task) -> Path | None:
        """Create this attempt's scratch folder under the work folder, or None.

        With no configured work folder there is nothing to keep scratch in, and
        the engine keeps its old behavior (its own temporary folders); a real
        delivery always has one. The attempt's owner pid is written into a
        marker file, so a later loop start-up can see who owned the scratch and
        remove it once that process is gone (t-GH-823).
        """
        if self.scratch_root is None:
            return None
        scratch = self.scratch_root / self._scratch_name(task.id)
        scratch.mkdir(parents=True, exist_ok=True)
        with suppress(OSError):
            (scratch / ".owner").write_text(str(os.getpid()), encoding="utf-8")
        self._scratch = scratch
        return scratch

    def _remove_scratch(self) -> None:
        """Remove this attempt's scratch folder, whatever the attempt did.

        The root of the engine's own scratch lives under the work folder and
        is removed when the attempt ends (t-GH-823), so nothing the engine
        wrote transiently is left to fill the disk. Best-effort: a removal
        that fails is not allowed to fail the delivery.
        """
        if self._scratch is None:
            return
        try:
            shutil.rmtree(self._scratch, ignore_errors=True)
        finally:
            self._scratch = None

    async def _prompt(self, session_id: str, text: str) -> None:
        """Send one user prompt to an ACP session."""
        async with self._connection() as conn:
            await conn.prompt(session_id=session_id, prompt=[TextContentBlock(type="text", text=text)])

    def _model_config_options(self) -> list[Any] | None:
        """The session options that pin the engine to the chosen model.

        The caller chooses the model (the project settings' or ``--model``);
        the adapter only passes it, as ``config_options`` on ``new_session``
        (DEL-R41, issue #151). ``None`` only when no model was given, which a
        real delivery never does: the entry refuses it before a session
        starts, so the engine can never fall back to a model of its own.
        """
        if not self.model:
            return None
        return [InitialSessionConfigOption2(config_id="model", value=self.model)]

    @staticmethod
    def _is_model_unknown(error: BaseException) -> bool:
        """Whether an engine error says the provider does not know the model."""
        text = str(error).lower()
        return "model" in text and any(marker in text for marker in _MODEL_UNKNOWN_MARKERS)

    def _raise_if_model_unknown(self, error: BaseException) -> None:
        """Turn a provider's unknown-model refusal into the delivery's cause.

        The delivery ends with ``ModelUnknownError`` and never retries with
        the engine's default model (DEL-R41): a fallback would hide which
        model failed. Any other error is left to the caller unchanged.
        """
        if isinstance(error, ModelUnknownError):
            raise error  # already translated; never wrap the cause twice
        if not self._is_model_unknown(error):
            return
        message = f"the provider does not know the model {self.model!r}: {error}"
        raise ModelUnknownError(message) from None

    async def _new_session(self, conn: ClientSideConnection, workspace: str) -> Any:
        """Start one ACP session with the chosen model, refusing a fallback.

        Every session the adapter starts goes through here, so the delivery
        path and the start path can never diverge on the model (the fault
        behind DEL-R41: ``deliver_issue`` sent no model at all).
        """
        try:
            return await conn.new_session(cwd=workspace, config_options=self._model_config_options())
        except Exception as error:
            self._raise_if_model_unknown(error)
            raise

    async def _remind_report_if_missing(
        self, task: Task, conn: ClientSideConnection, session_id: str, workspace: str
    ) -> None:
        """Ask once more, in the same session, when the turn left no report.

        The delivery reads ``.devorg/report.json`` to tie the passed checks to
        the criteria; a finished turn that leaves it off became a closed draft
        on 15 December (t-GH-951). So a successful turn that wrote no report
        gets one reminder on the same engine session, while the engine still
        holds the context, and the trace records that it was sent. The report
        is never committed: it stays untracked for the delivery to read and
        remove.
        """
        if _report_written(workspace):
            return
        self._record_report_reminder(task)
        await conn.prompt(session_id=session_id, prompt=[TextContentBlock(type="text", text=REPORT_REMINDER)])

    def _record_report_reminder(self, task: Task) -> None:
        """Journal that the engine was asked once more for its report.

        The reminder lands on the trace and the durable event sink as a
        ``task.progress`` record (the source the delivery reads); the human
        log line is skipped for task progress, as it is for every progress
        event (LOG-R16). It carries the task's real identifiers so the trace
        never names an invented scope.
        """
        observed_at = datetime.now(UTC)
        self._record_event(
            {
                "event_type": "task.progress",
                "task_id": task.id,
                "title": task.title,
                "organization_id": task.organization_id,
                "project_id": task.project_id,
                "source": self.engine_name,
                "occurred_at": observed_at.isoformat(),
                "payload": {
                    "report_reminder": True,
                    "agent_reported": True,
                },
            }
        )

    # -- AgentAdapter contract -------------------------------------------

    def start_work(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> None:
        """Start one attempt; a repeated start must not create a second owner."""

        async def _start() -> None:
            self._workspace = workspace  # the engine runs in this attempt's dev-org home (#647)
            self._scratch = self._make_scratch(task)
            try:
                async with self._connection() as conn:
                    # The attempt's own run identity, so every event this session
                    # journals is attributed to this attempt (issue #193).
                    self._current_attempt_id = attempt.id
                    # Send the configured model (if any) so the session does not
                    # fall back to OpenCode's free default ("Free usage limit
                    # reached" bug); the caller chooses the model, the adapter
                    # only passes it (issue #151, DEL-R41).
                    new = await self._new_session(conn, workspace)
                    attempt.engine_session_id = new.session_id
                    # Journal the session as started before the first prompt, so
                    # follow_run can show "starting session" instead of nothing:
                    # the ACP startup is minutes long and was otherwise a black
                    # box (#118). The engine session id travels with the event so
                    # the durable log owns the task -> session mapping (#155).
                    self._record_session(task, workspace, session_id=new.session_id)
                    # The brief (DEL-R40/DEL-E18): the task, the core's mandate and
                    # budget, then the adapter's own directive — the project's commit
                    # convention and the report instruction, which asks for an intent
                    # a newcomer can read. The adapter owns how its engine is told to
                    # work (section 4.1), so its directive belongs in the engine's
                    # text, never in the core's mandate.
                    prompt = (
                        f"Start task {task.id}: {task.title}\n"
                        f"Mandate: {mandate}\nBudget: {budget}\n{self.delivery_directive()}"
                    )
                    await conn.prompt(
                        session_id=new.session_id, prompt=[TextContentBlock(type="text", text=prompt)]
                    )
            finally:
                self._remove_scratch()

        asyncio.run(_start())

    def deliver_issue(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> str:
        """Run one delivery to completion in ``workspace``; return the commit sha.

        ACP engines write files but leave committing to a human, so this
        adapter owns the whole translation: it starts the session with the
        project's commit convention in the mandate, waits for the engine's
        work (the ACP follow_run channel is not built yet, so it polls the
        working tree), and commits leftover work itself rather than losing
        it. The core never needs to know any of this (section 4.1).

        The ACP SDK's ``prompt()`` blocks until the session is finished, so
        the prompt runs as a background task on the same connection while
        ``_wait_and_commit`` polls and journals concurrently. Waiting for
        the prompt *before* polling was the root cause of stalled
        deliveries: the commit safety net never ran while the engine worked.
        """

        async def _deliver() -> str:
            self._workspace = workspace  # the engine runs in this attempt's dev-org home (#647)
            self._scratch = self._make_scratch(task)
            try:
                async with self._connection() as conn:
                    # The attempt's own run identity: every event journaled by
                    # this delivery is attributed to this attempt (issue #193).
                    self._current_attempt_id = attempt.id
                    # The delivery session carries the chosen model too. Before
                    # DEL-R41 only start_work did, so a real delivery ran on the
                    # engine's default while the log named the configured model.
                    new = await self._new_session(conn, workspace)
                    attempt.engine_session_id = new.session_id
                    self._record_session(task, workspace)
                    # Reset the last session's usage and start this one's own
                    # clock before the first prompt, so the measured latency is
                    # this session's, never a stale figure (LOG-R24).
                    self._session_usage = None
                    self._session_started = time.monotonic()
                    # The delivery brief (DEL-R40/DEL-E18): the task, the core's
                    # mandate and budget, then the adapter's own directive — the
                    # project's commit convention and the report instruction, which
                    # asks for an intent a newcomer can read. The adapter owns how
                    # its engine is told to work (section 4.1), so its directive
                    # becomes part of the engine's text, never the core's mandate.
                    text = (
                        f"Start task {task.id}: {task.title}\n"
                        f"Mandate: {mandate}\nBudget: {budget}\n{self.delivery_directive()}"
                    )
                    prompt_task = asyncio.create_task(
                        conn.prompt(
                            session_id=new.session_id,
                            prompt=[TextContentBlock(type="text", text=text)],
                        )
                    )
                    try:
                        await self._wait_and_commit(
                            task=task,
                            budget=budget,
                            workspace=workspace,
                            session_done=prompt_task,
                            attempt=attempt,
                        )
                    except EngineError:
                        # The engine's session dropped (a ConnectionError) before
                        # _wait_and_commit finalized; its work may still be
                        # committed in the tree. The engine's own commit subjects
                        # still need normalization, or the delivery's PR is blocked
                        # by its own commits check (issue #227/#304). Normalize,
                        # then re-raise so the core still sees the failure.
                        self._normalize_engine_subjects(workspace)
                        raise
                    # The delivery finished its turn in time. If the engine left
                    # no report, ask once more in this same session while it still
                    # holds the context (t-GH-963); a finished turn that writes the
                    # report first is never asked twice.
                    await self._remind_report_if_missing(task, conn, new.session_id, workspace)
                    # The engine committed its own logical steps; its subjects are
                    # not validated by the rescue-commit fix (#185/#204), so a
                    # lowercase or over-long subject the engine wrote directly would
                    # still fail the delivery's commits CI check and block its own
                    # PR. Normalize them before handing the head back to the core,
                    # which pushes and opens the PR (issue #227).
                    return self._normalize_engine_subjects(workspace)
            finally:
                self._remove_scratch()

        return asyncio.run(_deliver())

    def delivery_directive(self) -> str:
        """The commit convention this adapter adds to every delivery mandate.

        ACP engines are told to commit each logical step themselves; the
        convention is the project's real one (AGENTS.md, scripts/readable.py),
        not a guessed variant. The adapter owns this, so the core stays
        engine-agnostic.
        """
        return (
            "\n\nWork in small logical steps and commit each one yourself with "
            "`git commit`, following this repository's commit convention "
            "(AGENTS.md, scripts/readable.py): start with a type (feat:/fix:/"
            "docs:/test:/refactor:), then an intent-first subject in English "
            "that states what the change is for and where it stood before, in "
            "words a newcomer could follow. Do not name a file or setting "
            "before that sentence is explained. Keep every sentence under 30 "
            "words (the readable.py limit) and the whole message under 80 "
            "words. Stage only the files of the current step with "
            "`git add <files>` — never `git add -A` — and make one commit per "
            "logical change. Leave the tree clean when you are done. "
            f"{AFFECTED_TESTS_RULE} "
            "When the work is complete, write the delivery's report to "
            "`.devorg/report.json` in the workspace: a JSON object with "
            '`"schema": "dev-org.engine-report.v1"` and four keys — `intent` '
            "(two to five plain sentences: what this change is for and where "
            "it stood before. Write the intent for someone who does not know "
            "the code, and explain any word a newcomer would not know), "
            "`changed` (one short sentence per thing that "
            "is different now), `weak_points` (the weakest parts a reviewer "
            "should push on), and `criteria` (a map from each acceptance "
            "criterion's number to the full `path::test` name that proves "
            "it). Write the words in plain English with no commit hashes, no "
            "file names up front, no AI phrasing. Do not commit that file; "
            "it stays untracked for the delivery to read and remove."
        )

    async def _wait_and_commit(
        self,
        *,
        task: Task,
        budget: str,
        workspace: str,
        session_done: asyncio.Task[object] | None = None,
        attempt: Attempt | None = None,
    ) -> str:
        """Wait for the engine's work while its session runs, then ensure commit.

        The ACP SDK's ``prompt()`` blocks until the session finishes, so the
        session runs as a background task and this polls the working tree
        *concurrently* — that is what makes the commit safety net reachable
        (the stalled-delivery root cause). Commits and file changes are
        journaled as they appear (follow shows the delivery moving); when the
        session ends, leftover uncommitted work is committed or the engine's
        own commit is returned. A clean tree at session end means nothing was
        produced.
        """
        budget_s = int(re.sub(r"\D", "", budget) or 300)
        deadline = time.monotonic() + budget_s
        git = self._git_runner(workspace)
        # The delivery branch is created from origin/main, never by resetting
        # local main (delivery.py _ensure_clean_workspace, issue #173). So the
        # "did the engine commit?" baseline must also be origin/main when a
        # remote exists; a stale local main would make head != base_sha at
        # session start, journaling the base commit as the engine's own and
        # dropping the engine's working-tree changes (issue #188).
        base_ref = "origin/main" if git("remote").strip() else "main"
        base_sha = git("rev-parse", base_ref).strip()
        # The set of files the engine touched this run. Only these are ever
        # staged when a leftover commit is needed: never ``git add -A``, which
        # would sweep unrelated edits into the delivery (issue #251).
        touched: set[str] = set()
        while time.monotonic() < deadline:
            head = git("rev-parse", "HEAD").strip()
            status = git("status", "--porcelain").strip()
            if head != base_sha:
                # The engine committed on its own — the expected path. Journal
                # the commit as verified progress, but do not return yet: the
                # session may still be working, and returning would cancel it.
                self._record_commit(task, workspace, commit_sha=head)
            if status:
                # Record the observed change so follow_run can report honest,
                # source-verified progress: the files the engine has touched.
                self._record_progress(task, workspace, status)
                touched.update(self._status_files(status))
            if session_done is not None:
                if await self._session_still_running(session_done):
                    continue  # the engine is still working; keep polling
            else:
                # No live session (a test double): poll on a fixed cadence.
                await asyncio.sleep(5)
            if session_done is not None:
                # The session is done; take its own usage report so the one
                # ``session.usage`` record of this session can carry it.
                self._capture_prompt_usage(session_done)
            return self._finalize(task, workspace, git, base_sha=base_sha, touched=touched, attempt=attempt)
        # The budget ran out while the engine was still working: the delivery
        # is partial, never finished-looking. The produced commit and any
        # leftover engine work are preserved, and the runner is told to open a
        # draft PR with a split request instead of closing the issue.
        if session_done is not None:
            self._capture_prompt_usage(session_done)
        return self._finalize(
            task, workspace, git, base_sha=base_sha, touched=touched, budget_reached=True, attempt=attempt
        )

    @staticmethod
    def _status_files(status: str) -> set[str]:
        """The file paths a porcelain status listing names.

        Only files the engine actually touched belong in this set; it is what
        a leftover commit stages (never ``git add -A``). Porcelain v1 lines
        are "XY path" (modified/added/deleted/renamed/untracked); a rename is
        "R  old -> new", whose target is the last token. Spaces inside paths
        are not handled (the same approximation the progress journal uses).
        """
        files: set[str] = set()
        for line in status.splitlines():
            parts = line.split() if line.strip() else []
            if parts:
                files.add(parts[-1])
        return files

    def _finalize(
        self,
        task: Task,
        workspace: str,
        git: Callable[..., str],
        *,
        base_sha: str,
        touched: set[str],
        budget_reached: bool = False,
        attempt: Attempt | None = None,
    ) -> str:
        """The session is done: prefer the engine's commit, else commit leftover work.

        Returns the commit sha that ends the delivery. The engine's own
        commit is journaled here too, because the session may finish between
        polls — the final head is progress even if no poll saw it move. A
        clean tree at session end is "no change": nothing was produced.

        Work the engine left uncommitted is committed by dev-org itself under
        the fixed message of GIT-R8/GIT-E10, staging only the files the engine
        was seen to touch (DEL-R13). The reason in that message says whether
        the attempt ran out of its time or ended in time. Only the attempt
        that ran out of its time is partial (issue #251): the budget ran out
        before the engine finished, so the leftover is committed and
        ``DeliveryPartial`` is raised so the runner opens a draft PR rather
        than closing the issue. A leftover committed when the attempt ended in
        time is carried as a normal part of the delivery and judged like any
        other — not a draft (GIT-R8).
        """
        final_head = git("rev-parse", "HEAD").strip()
        left_work = bool(git("status", "--porcelain").strip())
        budget_reason = self._budget_reason(stops_early=budget_reached)
        if final_head != base_sha:
            self._record_commit(task, workspace, commit_sha=final_head)
            if left_work:
                self._commit_leftover(
                    task, workspace, git, touched=touched, budget_reason=budget_reason, attempt=attempt
                )
            if budget_reached:
                raise DeliveryPartialError(
                    git("rev-parse", "HEAD").strip(),
                    reason=self._partial_reason(task, budget_reason=budget_reason),
                )
            return git("rev-parse", "HEAD").strip()
        if left_work:
            head = self._commit_leftover(
                task, workspace, git, touched=touched, budget_reason=budget_reason, attempt=attempt
            )
            if budget_reached:
                raise DeliveryPartialError(
                    head,
                    reason=self._partial_reason(task, budget_reason=budget_reason),
                )
            return head
        message = "engine made no change; nothing opened"
        raise EngineError(message)

    @staticmethod
    def _partial_reason(task: Task, *, budget_reason: str) -> str:
        """A short reason for a partial delivery, for the draft PR body.

        Only a delivery that ran out of its time is partial today (GIT-R8): a
        leftover commit made when the attempt ended in time is carried as a
        normal part of the delivery, not a draft (the ended-in-time work is
        judged like any other). ``budget_reason`` is the fixed reason phrasing
        (``stopped so that the local checks could run``), so the draft's
        reason and the commit message cannot disagree about what stopped the
        delivery.
        """
        return f"{task.id}: {budget_reason}"

    def _commit_leftover(
        self,
        task: Task,
        workspace: str,
        git: Callable[..., str],
        *,
        touched: set[str],
        budget_reason: str,
        attempt: Attempt | None = None,
    ) -> str:
        """Commit the engine's leftover work, staging only the files it named.

        Only the files the engine touched are staged — never ``git add -A``,
        which would sweep unrelated edits into the delivery (issue #251). An
        empty set with uncommitted work means the engine named nothing we can
        attribute to it, so nothing is committed and the delivery stops;
        attributing someone else's edits to the engine would be dishonest.
        The commit is dev-org's own, under the fixed message of GIT-R8/GIT-E10
        (GIT-R4: the one message dev-org writes itself, never the engine's).
        """
        files = sorted(name for name in touched if name)
        if not files:
            msg = "uncommitted work remains but no engine-named file could be staged; nothing committed"
            raise EngineError(msg)
        git("add", *files)
        message = self._leftover_message(
            task=task, git=git, files=files, budget_reason=budget_reason, attempt=attempt
        )
        git("commit", "-m", message)
        head = git("rev-parse", "HEAD").strip()
        self._record_commit(task, workspace, commit_sha=head)
        return head

    @staticmethod
    def _budget_reason(*, stops_early: bool) -> str:
        """The fixed GIT-E8 reason phrase; ``stops_early`` false means the attempt ended in time.

        t-GH-931: the engine's working budget now withholds the local checks'
        time, so a session that reaches its deadline stopped to let the checks
        decide the delivery rather than running out of an unqualified thirty
        minutes. GIT-R8: only the reason, numbers, slug and paths change in
        dev-org's own commit.
        """
        if stops_early:
            return "stopped so that the local checks could run"
        return "ended in time"

    def _leftover_message(
        self,
        task: Task,
        git: Callable[..., str],
        *,
        files: list[str],
        budget_reason: str,
        attempt: Attempt | None = None,
    ) -> str:
        """The fixed message dev-org writes for the engine's leftover work (GIT-E10).

        Only the reason, numbers, slug and paths change; the rest is the exact
        prose of GIT-E10, written by dev-org and never by a model (GIT-R4's one
        self-written commit). The subject ends with the branch's slug, spaced,
        so no two such pull requests share a title; the counts read ``1 file``
        or ``2 files``. The ``Attempt`` reference uses the attempt dev-org is
        delivering, and the ``Issue`` number comes from the task's own id.
        """
        slug = self._branch_slug(git)
        count = "1 file" if len(files) == 1 else f"{len(files)} files"
        issue_number = self._issue_number(task)
        attempt_ref = self._attempt_number(attempt)
        lines = [
            f"chore: Keep unfinished work on {slug}",
            "",
            f"Attempt {attempt_ref} on issue #{issue_number} {budget_reason}, and the engine had",
            f"not committed {count} it changed. dev-org kept them here as they",
            "were, so that the work is not lost.",
            "",
            "dev-org wrote this message; no model did. The local checks run after",
            "this commit, and the pull request says how they went.",
            "",
            "The details, for whoever maintains this:",
            *[f"- {path}" for path in files],
        ]
        return "\n".join(lines)

    @staticmethod
    def _issue_number(task: Task) -> str:
        """The bare issue number, from the task's external id (``GH-16`` -> ``16``)."""
        external_id = task.external_id or task.id
        match = re.search(r"(\d+)\s*$", external_id)
        return match.group(1) if match else external_id

    @staticmethod
    def _attempt_number(attempt: Attempt | None) -> str:
        """The attempt's ordinal in the leftover message (GIT-E10's fixed form).

        GIT-E10's narrative names the attempt by number. dev-org counts
        attempts for the issue (the trailer table's source for the ``Attempt``
        trailer), and that per-issue ordinal is Slice 1's machine-table
        concern, which this slice does not track. Until the loop records it,
        the message reads ``Attempt 1`` (the reference form); the commit's own
        ``Attempt`` trailer still names the real attempt, so identity is never
        lost between one delivery and the next.
        """
        del attempt
        return "1"

    def _branch_slug(self, git: Callable[..., str]) -> str:
        """The delivery branch's slug, spaced (``orders-export`` -> ``orders export``).

        The subject of dev-org's own leftover commit must end with the branch's
        slug, spaced, so no two such pull requests share a title (GIT-R8/GIT-E10).
        The slug is the branch name after ``devorg/<number>-``; a branch that
        does not match that shape falls back to the branch name itself.
        """
        branch = git("rev-parse", "--abbrev-ref", "HEAD").strip()
        match = re.match(r"^devorg/[0-9]+-(.+)$", branch)
        slug = match.group(1) if match else branch
        return slug.replace("-", " ")

    @classmethod
    def _subject_is_compliant(cls, subject: str) -> bool:
        """Whether a subject passes committed's capitalization and length rules.

        The two rules that block a delivery's own PR (issue #227): the
        descriptive word after an optional type token must start uppercase
        (``subject_capitalized``) and the whole subject must fit committed's
        ``subject_length = 72`` (issue #204). Anything else about the subject
        (imperative grammar, punctuation) is out of scope here.
        """
        subject = subject.strip()
        if not subject or len(subject) > _SUBJECT_LIMIT:
            return False
        match = _SUBJECT_TYPE.match(subject)
        rest = (match.group(2) if match else subject).lstrip()
        return bool(rest) and not rest[0].islower()

    @classmethod
    def _normalize_subject(cls, subject: str) -> str:
        """Rewrite one subject into a committed-compliant form, deterministically.

        Keeps an existing conventional type token (lowercase, as committed
        requires) and rewrites only the descriptive part: the first word is
        capitalized (issue #227, the lowercase ``make`` live failure) and the
        subject is cut at a word boundary when it would exceed the 72-char
        limit (issue #204). Trailing punctuation is trimmed (committed's
        ``subject_not_punctuated``). The change itself is untouched: only the
        message line changes, never the tree.
        """
        subject = subject.strip()
        if not subject:
            return subject
        match = _SUBJECT_TYPE.match(subject)
        head = match.group(1) if match else ""
        rest = (match.group(2) if match else subject).strip()
        if not head:
            return rest[:_SUBJECT_LIMIT].rstrip()
        if rest and rest[0].islower():
            rest = rest[0].upper() + rest[1:]
        # The whole subject is "type: description"; leave room for the type and
        # its ": " so the result fits the 72-char limit, then cut the
        # description at the last whole word before the limit.
        room = _SUBJECT_LIMIT - len(head) - 2  # two: the ": " after the type
        cut = rest[:room]
        if len(rest) > room and " " in cut:
            cut = cut.rsplit(" ", 1)[0]
        return f"{head} {cut}".rstrip()

    @classmethod
    def _rewrite_message(cls, message: str) -> str:
        """The msg-filter body: rewrite only a non-compliant subject, else as-is.

        Used as ``git filter-branch --msg-filter`` so delivery-branch commits
        with a lowercase or over-long subject are normalized before push while
        every other line of the message is preserved exactly.
        """
        subject, sep, rest = message.partition("\n")
        if cls._subject_is_compliant(subject):
            return message
        return cls._normalize_subject(subject) + (f"{sep}{rest}" if sep else "")

    def _normalize_engine_subjects(self, workspace: str) -> str:
        """Make the engine's own delivery commits pass committed; return new HEAD.

        The leftover commit dev-org makes itself (``_leftover_message``) already
        satisfies committed (#185, #204), but the engine is told to commit each
        logical step itself and its own subjects are not validated anywhere. A
        lowercase or over-long subject the engine wrote directly fails CI and
        blocks the delivery's own PR (#227). This rewrites those subjects
        deterministically, preserving every change; already-compliant subjects
        are left untouched and churn no shas. The branch's HEAD is returned
        either way.
        """
        git = self._git_runner(workspace)
        base_ref = "origin/main" if git("remote").strip() else "main"
        base_sha = git("rev-parse", base_ref).strip()
        subjects = git("log", "--format=%s", f"{base_sha}..HEAD").splitlines()
        if not any(not self._subject_is_compliant(subject) for subject in subjects):
            return git("rev-parse", "HEAD").strip()
        script = self._subject_filter_script()
        git_bin = shutil.which("git") or "git"
        try:
            # A msg-filter that imports this adapter's own normalizer, so the
            # rewrite rule lives in exactly one place. filter-branch runs it in
            # the workspace, rewrites only messages, and preserves every tree.
            rewritten = sp.run(  # noqa: S603 - git with our own arguments
                [
                    git_bin,
                    "filter-branch",
                    "-f",
                    "--msg-filter",
                    f"{sys.executable} {script}",
                    "--",
                    f"{base_sha}..HEAD",
                ],
                cwd=workspace,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        finally:
            Path(script).unlink(missing_ok=True)
        if rewritten.returncode != 0:
            detail = rewritten.stderr.strip()[-200:]
            msg = f"could not normalize the engine's commit subjects: {detail}"
            raise EngineError(msg)
        return git("rev-parse", "HEAD").strip()

    @staticmethod
    def _subject_filter_script() -> str:
        """A temporary msg-filter script that runs this adapter's normalizer.

        filter-branch runs its msg-filter through a shell, so a ``-c "..."`
        program with embedded quotes does not survive that shell; a plain
        script path does. The script imports this module's own
        ``_rewrite_message`` via the same interpreter (``sys.executable``), so
        the normalization rule lives here, not in a second copy.
        """
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fetch:
            fetch.write(
                "import sys\n"
                "from dev_org.agents.acp_adapter import AcpAdapter\n"
                "sys.stdout.write(AcpAdapter._rewrite_message(sys.stdin.read()))\n"
            )
        return fetch.name

    @staticmethod
    def _git_runner(workspace: str) -> Callable[..., str]:
        """A git runner bound to the workspace, raising EngineError on failure."""

        def git(*args: str) -> str:
            found = shutil.which("git")
            if not found:
                message = "git is not installed"
                raise EngineError(message)
            done = sp.run(  # noqa: S603 - git with our own arguments
                [found, *args], cwd=workspace, capture_output=True, text=True, timeout=60, check=False
            )
            if done.returncode != 0:
                message = f"git {' '.join(args)} failed: {done.stderr.strip()[-200:]}"
                raise EngineError(message)
            return done.stdout

        return git

    async def _session_still_running(self, session_done: asyncio.Task[object]) -> bool:
        """Whether the session is still working; a failed session is EngineError.

        Returns True when the session has not finished yet (keep polling).
        A session that raised is surfaced as EngineError, or as
        ModelUnknownError when the cause is a model the provider does not
        know (DEL-R41); a finished one returns False so the caller finalizes
        the delivery.
        """
        try:
            await asyncio.wait_for(asyncio.shield(session_done), timeout=5)
        except TimeoutError:
            return True  # still working
        except Exception as error:  # noqa: BLE001 - every session failure is a delivery failure
            self._raise_if_model_unknown(error)
            msg = f"the engine session failed: {error}"
            raise EngineError(msg) from None
        return False

    def _capture_prompt_usage(self, session_done: asyncio.Task[object]) -> None:
        """Take a finished session's own usage report into ``self._session_usage``.

        The ACP ``prompt`` result carries the provider's own token counts when
        the engine reports them (``input_tokens``/``output_tokens``, LOG-R24);
        dev-org's own clock measured the session's latency. Best-effort: a
        session that ended without a result, or that reported no usage, leaves
        the figures unknown rather than fabricated, and never raises into the
        delivery (a usage failure never changes the work, A28).
        """
        usage = None
        try:
            response = session_done.result()
            usage = getattr(response, "usage", None)
        except Exception:  # noqa: BLE001 - a session with no result reports no usage
            usage = None
        tokens_in: int | None = None
        tokens_out: int | None = None
        if usage is not None:
            tokens_in = _usage_int(getattr(usage, "input_tokens", None))
            tokens_out = _usage_int(getattr(usage, "output_tokens", None))
        latency_ms: int | None = None
        if self._session_started is not None:
            latency_ms = round((time.monotonic() - self._session_started) * 1000)
        self._session_usage = SessionUsage(
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=latency_ms,
        )

    def session_usage(self) -> SessionUsage | None:
        """What the last delivery session reported it used, or None.

        The core reads this after the engine session ends to journal one
        ``session.usage`` record (LOG-R34). ``None`` stands for "no session has
        ended and reported its figures"; the delivered engine reports its own
        token counts through the ACP reply, and the latency is dev-org's clock.
        """
        return self._session_usage

    def deliver_message(
        self, message_id: str, sender: str, recipient: str, task_id: str, payload: str
    ) -> None:
        """Deliver a message tied to the task, distinct from a result.

        The message goes to the recipient's live session through opencode's
        HTTP synthetic-input API (delivery ``steer``, issue #156) — not a
        second ACP prompt, which opencode refuses while a prompt is active
        (measured in #156). ``recipient`` is the engine session id; the
        message id and task id are logged by the core.
        """
        del message_id, task_id  # the core logs ids; the steer carries the text
        SessionSteer().steer(session_id=recipient, text=f"[{sender}] {payload}")

    def follow_run(self, attempt: Attempt) -> list[Event]:
        """Yield normalized events for verified progress from the working tree.

        ACP engines do not yet stream session/update heartbeats (that lands
        with issue #10), so the honest source of progress is what the engine
        has actually produced: the files the adapter observed changing while
        it waited. Each observed change becomes a ``task.progress`` event, so
        status comes from the real working tree, never fabricated (section
        4.2 "follow run", section 8.1). No change observed means no event:
        an absent heartbeat is unmarked progress, not a fake completion.
        """
        snapshots = self._progress.get(attempt.task_id, [])
        events: list[Event] = []
        for snapshot in snapshots:
            if snapshot.get("session_started"):
                events.append(
                    _event(
                        "session.started",
                        attempt,
                        {
                            "session_started": True,
                            "observed_at": snapshot["observed_at"],
                            "agent_reported": True,
                        },
                    )
                )
            elif "commit" in snapshot:
                events.append(
                    _event(
                        "task.progress",
                        attempt,
                        {
                            "commit": snapshot["commit"],
                            "commit_subject": snapshot["commit_subject"],
                            "observed_at": snapshot["observed_at"],
                            "agent_reported": True,
                        },
                    )
                )
            else:
                events.append(
                    _event(
                        "task.progress",
                        attempt,
                        {
                            "files_changed": snapshot["files_changed"],
                            "files": snapshot["files"],
                            "observed_at": snapshot["observed_at"],
                            # The engine claims this itself; the view must present
                            # it as agent-reported, never as a verified result (§8.2).
                            "agent_reported": True,
                        },
                    )
                )
        return events

    def _record_progress(self, task: Task, workspace: str, status: str) -> None:
        """Journal one observed working-tree snapshot for a task.

        Only files the engine actually touched are kept; the listing is
        bounded so a journal cannot grow without limit while a long delivery
        waits. When a trace file is set, the event is also appended there as
        one JSON line, so a separate follow process can read it. The trace
        carries the task's real organization and project ids, so the view
        never fabricates scope.
        """
        files = [line.split()[-1] if line.split() else "" for line in status.splitlines() if line.strip()]
        snapshots = self._progress.setdefault(task.id, [])
        observed_at = datetime.now(UTC)
        snapshot = {
            "files_changed": len(files),
            "files": files[:20],  # bounded: the journal stays small
            "observed_at": observed_at.isoformat(),
            "workspace": workspace,
        }
        snapshots.append(snapshot)
        self._record_event(
            {
                "event_type": "task.progress",
                "task_id": task.id,
                "title": task.title,
                "organization_id": task.organization_id,
                "project_id": task.project_id,
                "source": self.engine_name,
                "occurred_at": observed_at.isoformat(),
                "payload": {
                    "files_changed": snapshot["files_changed"],
                    "files": snapshot["files"],
                    # The engine claims this itself; the view must present
                    # it as agent-reported, never as verified (§8.2).
                    "agent_reported": True,
                },
            },
        )

    def _record_session(self, task: Task, workspace: str, *, session_id: str | None = None) -> None:
        """Journal the session as started, so startup is not a black box.

        The ACP session takes minutes to begin working; before #118 there
        was no signal between "engine starting" and "engine dead". This
        marker makes the very start visible, and the trace carries it for a
        separate follow process.

        ``session_id`` is the engine's own session id (issue #155): carried
        in the event payload, it is the durable task -> session mapping the
        drill-in view reads to show the engine's own history.
        """
        observed_at = datetime.now(UTC)
        snapshots = self._progress.setdefault(task.id, [])
        snapshots.append(
            {
                "session_started": True,
                "observed_at": observed_at.isoformat(),
                "workspace": workspace,
            }
        )
        payload: dict[str, object] = {"session_started": True, "agent_reported": True}
        if session_id:
            payload["engine_session_id"] = session_id
        self._record_event(
            {
                "event_type": "session.started",
                "task_id": task.id,
                "title": task.title,
                "organization_id": task.organization_id,
                "project_id": task.project_id,
                "source": self.engine_name,
                "occurred_at": observed_at.isoformat(),
                "payload": payload,
            }
        )

    def _record_commit(self, task: Task, workspace: str, *, commit_sha: str) -> None:
        """Journal one commit the engine made itself, as verified progress.

        The engine committing on its own is the expected path, but until
        #117 nothing was journaled on it, so follow_run reported no progress
        on exactly the deliveries that worked. The commit subject is the
        engine's own intent-first words, and the sha is the verified fact.
        """
        subject = ""
        try:
            found = shutil.which("git")
            if found is not None:
                done = sp.run(  # noqa: S603 - git with our own arguments
                    [found, "log", "-1", "--format=%s", commit_sha],
                    cwd=workspace,
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                )
                subject = done.stdout.strip()
        except OSError:
            subject = ""  # a best-effort label; the sha is still the fact
        observed_at = datetime.now(UTC)
        snapshots = self._progress.setdefault(task.id, [])
        snapshots.append(
            {
                "commit": commit_sha,
                "commit_subject": subject or commit_sha[:12],
                "observed_at": observed_at.isoformat(),
                "workspace": workspace,
            }
        )
        self._record_event(
            {
                "event_type": "task.progress",
                "task_id": task.id,
                "title": task.title,
                "organization_id": task.organization_id,
                "project_id": task.project_id,
                "source": self.engine_name,
                "occurred_at": observed_at.isoformat(),
                "payload": {
                    "commit": commit_sha,
                    "commit_subject": subject or commit_sha[:12],
                    "agent_reported": True,
                },
            }
        )

    def _record_event(self, record: dict[str, object]) -> None:
        """Record one observed event to every configured sink.

        The JSONL trace (temporary) and the durable event sink (issue #90)
        both receive the same record. Each sink is best-effort: a write
        failure must never fail the delivery it is only reporting on.

        The record is stamped with the running attempt's own identity when
        one is active (issue #193), so the trace and the durable log can
        attribute the event to its specific run instead of the whole task.
        """
        if self._current_attempt_id and not record.get("attempt_id"):
            record["attempt_id"] = self._current_attempt_id
        if self.trace_path is not None:
            self._append_trace(self.trace_path, record)
        if self.event_sink is not None:
            try:
                self.event_sink(record)
            except Exception:  # noqa: BLE001 - a durable-log failure never fails the delivery
                return

    def _append_trace(self, path: Path, record: dict[str, object]) -> None:
        """Append one JSON line to the trace file, creating it if needed."""
        try:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")
        except OSError:
            # The trace is best-effort observability: a write failure must
            # never fail the delivery it is only reporting on.
            return

    def interrupt_and_end(self, attempt: Attempt) -> None:
        """Confirm actual stop, what is secured, and what still runs."""
        msg = "session/cancel lands with the interrupt test in #10"
        raise NotImplementedError(msg)

    def continue_or_hand_over(self, attempt: Attempt, checkpoint: Checkpoint) -> None:
        """Resume the session, or continue from the organization's checkpoint."""
        msg = "session/resume lands with the handover test in #10"
        raise NotImplementedError(msg)

    def deliver_result(self, attempt: Attempt) -> None:
        """Return artifacts, evidence, unresolved items, and next action."""
        msg = "result delivery lands with the pilot in #11"
        raise NotImplementedError(msg)


def _usage_int(value: object) -> int | None:
    """One integer part of a usage reply, ``None`` when it is not a number."""
    if isinstance(value, bool):
        return None
    return value if isinstance(value, int) else None


class OpenCodeApcAdapter(AcpAdapter):
    """OpenCode over ACP (``opencode acp``), per ADR-DEV-005."""

    engine_name = "opencode"
    engine_version = OPENCODE_VERSION

    def __init__(
        self,
        *,
        command: str = "opencode",
        version: str | None = None,
        trace_path: Path | None = None,
        event_sink: Callable[[dict[str, object]], None] | None = None,
        model: str | None = None,
        engine_env: Mapping[str, str] | None = None,
        scratch_root: Path | None = None,
    ) -> None:
        """Bind the adapter to the OpenCode command and the pinned version."""
        super().__init__(
            command=command,
            version=version,
            acp_args=("acp",),
            trace_path=trace_path,
            event_sink=event_sink,
            model=model,
            engine_env=engine_env,
            scratch_root=scratch_root,
        )


class HermesApcAdapter(AcpAdapter):
    """Hermes over ACP (``hermes-acp``), a documented fourth engine (ADR-DEV-009)."""

    engine_name = "hermes"
    engine_version = HERMES_VERSION

    def __init__(
        self,
        *,
        command: str = "hermes-acp",
        version: str | None = None,
        trace_path: Path | None = None,
        event_sink: Callable[[dict[str, object]], None] | None = None,
        model: str | None = None,
        engine_env: Mapping[str, str] | None = None,
        scratch_root: Path | None = None,
    ) -> None:
        """Bind the adapter to the Hermes ACP command and the pinned version."""
        super().__init__(
            command=command,
            version=version,
            trace_path=trace_path,
            event_sink=event_sink,
            model=model,
            engine_env=engine_env,
            scratch_root=scratch_root,
        )


def _event(event_type: str, attempt: Attempt, payload: dict[str, object]) -> Event:
    """Build one normalized event tied to the attempt (event schema v1)."""
    return Event(
        id=f"ev-{uuid.uuid4().hex[:12]}",
        event_type=event_type,
        organization_id="",
        project_id="",
        task_id=attempt.task_id,
        attempt_id=attempt.id,
        source="acp",
        occurred_at=datetime.now(UTC),
        recorded_at=datetime.now(UTC),
        payload=payload,
    )


__all__ = [
    "HERMES_VERSION",
    "OPENCODE_VERSION",
    "OWNER_ENV",
    "AcpAdapter",
    "HermesApcAdapter",
    "OpenCodeApcAdapter",
]
