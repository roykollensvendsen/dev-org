"""The adapter that runs a delivery on an engine over the Agent Client Protocol.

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
import os
import re
import shutil
import signal
import subprocess as sp
import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from acp.client.connection import (  # type: ignore[attr-defined]  # SDK does not export these in __all__
    InitialSessionConfigOption2,
    TextContentBlock,
)
from acp.stdio import spawn_agent_process

from dev_org.agents.acp import directive, environment, finish, subjects, trace
from dev_org.agents.acp.client import _Client
from dev_org.agents.brief import decided_first
from dev_org.agents.protocol import (
    OWNER_ENV,
    Capabilities,
    EngineError,
    ModelUnknownError,
    SessionUsage,
)
from dev_org.agents.report_shape import REPORT_REMINDER
from dev_org.agents.retry_count import RetryCount
from dev_org.agents.session_steer import SessionSteer
from dev_org.state.models import Event

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Mapping

    from acp.client.connection import ClientSideConnection

    from dev_org.state.models import Attempt, Checkpoint, Task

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


def _report_written(workspace: str) -> bool:
    """Whether the engine left its report where the delivery reads it (t-GH-951)."""
    return (Path(workspace) / ".devorg" / "report.json").is_file()


def _end_process_group(pgid: int) -> None:
    """Kill every process left in an engine session's group; gone is fine.

    The session ends when its connection closes, whatever ended it (the
    engine finished, its time ran out, or it crashed); everything the engine
    started in its own group dies with it, so no child outlives the session
    (t-GH-879). ``OSError`` covers a group already gone or one a test may not
    touch, and either way yields the same clean result.
    """
    try:
        os.killpg(pgid, signal.SIGKILL)
    except OSError:
        return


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
        self._retry_count = RetryCount()  #: retried calls this session needed (t-GH-834)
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
        """The spawned engine's environment, for this attempt's tree and scratch."""
        return environment.engine_environment(
            attempt_id=self._current_attempt_id,
            workspace=workspace or self._workspace,
            engine_env=self.engine_env,
            scratch=self._scratch,
        )

    _adopt_engine_group = staticmethod(environment.adopt_engine_group)
    _scratch_name = staticmethod(environment.scratch_name)

    def _make_scratch(self, task: Task) -> Path | None:
        """Create this attempt's scratch folder under the work folder, or None."""
        self._scratch = environment.make_scratch(self.scratch_root, task.id)
        return self._scratch

    def _remove_scratch(self) -> None:
        """Remove this attempt's scratch folder, whatever the attempt did."""
        try:
            environment.remove_scratch(self._scratch)
        finally:
            self._scratch = None

    def delivery_directive(self) -> str:
        """The commit convention this adapter adds to every delivery mandate."""
        return directive.delivery_directive()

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
        """The session is done: prefer the engine's commit, else commit leftover work."""

        def record(sha: str) -> None:
            self._record_commit(task, workspace, commit_sha=sha)

        return finish.finalize(
            finish.Finish(task=task, git=git, record_commit=record, attempt=attempt),
            base_sha=base_sha,
            touched=touched,
            budget_reached=budget_reached,
        )

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[ClientSideConnection]:
        """A connected, initialized ACP session with the agent subprocess.

        The engine process runs with the own dev-org home of the attempt
        this adapter last started (#647), and starts in that attempt's own
        scratch folder under the work folder (t-GH-823), never in ``/tmp``.
        Everything the engine starts during the session runs in one process
        group dev-org ends when the session ends (GH-879): the SDK's own
        shutdown stops only the engine process, leaving the checks and
        child commands a model ran still alive to outlive the session, so
        this tears down the whole group the engine led.
        """
        cwd = self._scratch
        if cwd is None:
            cwd = Path("/tmp/opencode")  # fallback for an older caller with no work folder
        if cwd is not None:
            cwd.mkdir(parents=True, exist_ok=True)
        engine_pgid: int | None = None
        try:
            async with spawn_agent_process(
                _Client(self._retry_count),
                self.command,
                *self.acp_args,
                env=self._engine_environment(),
                cwd=str(cwd) if cwd is not None else None,
            ) as (
                conn,
                process,
            ):
                engine_pid = getattr(process, "pid", None)
                engine_pgid = self._adopt_engine_group(engine_pid) if isinstance(engine_pid, int) else None
                await conn.initialize(protocol_version=1)
                yield conn
        finally:
            if engine_pgid is not None:
                _end_process_group(engine_pgid)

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
            # The attempt's own run identity, so every event this session journals is
            # attributed to it (issue #193) and the engine carries its mark (issue #1252).
            self._current_attempt_id = attempt.id
            try:
                async with self._connection() as conn:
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
                        f"Mandate: {decided_first(mandate)}\nBudget: {budget}\n{self.delivery_directive()}"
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
            # The attempt's own run identity: every event journaled by this delivery is
            # attributed to it (issue #193) and the engine carries its mark (issue #1252).
            self._current_attempt_id = attempt.id
            try:
                async with self._connection() as conn:
                    # The delivery session carries the chosen model too. Before
                    # DEL-R41 only start_work did, so a real delivery ran on the
                    # engine's default while the log named the configured model.
                    new = await self._new_session(conn, workspace)
                    attempt.engine_session_id = new.session_id
                    self._record_session(task, workspace)
                    # Reset the last session's usage and start this one's own
                    # clock before the first prompt, so the measured latency is
                    # this session's, never a stale figure (LOG-R24).
                    self._session_usage, self._retry_count.retries = None, 0
                    self._session_started = time.monotonic()
                    # The delivery brief (DEL-R40/DEL-E18): the task, the core's
                    # mandate and budget, then the adapter's own directive — the
                    # project's commit convention and the report instruction, which
                    # asks for an intent a newcomer can read. The adapter owns how
                    # its engine is told to work (section 4.1), so its directive
                    # becomes part of the engine's text, never the core's mandate.
                    text = (
                        f"Start task {task.id}: {task.title}\n"
                        f"Mandate: {decided_first(mandate)}\nBudget: {budget}\n{self.delivery_directive()}"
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
                        subjects.normalize_engine_subjects(workspace, self._git_runner(workspace))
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
                    return subjects.normalize_engine_subjects(workspace, self._git_runner(workspace))
            finally:
                self._remove_scratch()

        return asyncio.run(_deliver())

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
                touched.update(finish.status_files(status))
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
            retries=self._retry_count.retries,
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

    def _trace_target(self) -> trace.TraceTarget:
        """Where this adapter's records go, for the running attempt."""
        return trace.TraceTarget(self.engine_name, self.trace_path, self.event_sink, self._current_attempt_id)

    def _record_progress(self, task: Task, workspace: str, status: str) -> None:
        """Journal one observed working-tree snapshot for a task."""
        snapshots = self._progress.setdefault(task.id, [])
        trace.record_progress(self._trace_target(), snapshots, task, workspace, status)

    def _record_session(self, task: Task, workspace: str, *, session_id: str | None = None) -> None:
        """Journal the session as started, so startup is not a black box."""
        snapshots = self._progress.setdefault(task.id, [])
        trace.record_session(self._trace_target(), snapshots, task, workspace, session_id)

    def _record_commit(self, task: Task, workspace: str, *, commit_sha: str) -> None:
        """Journal one commit the engine made itself, as verified progress."""
        snapshots = self._progress.setdefault(task.id, [])
        trace.record_commit(self._trace_target(), snapshots, task, workspace, commit_sha)

    def _record_event(self, record: dict[str, object]) -> None:
        """Record one observed event to every configured sink."""
        trace.record_event(self._trace_target(), record)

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


__all__ = ["OWNER_ENV", "AcpAdapter"]
