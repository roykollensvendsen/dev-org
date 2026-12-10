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
import subprocess as sp
import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from acp.client.connection import Client, InitialSessionConfigOption2, TextContentBlock  # type: ignore[attr-defined]  # SDK does not export these in __all__
from acp.stdio import spawn_agent_process

from dev_org.agents.protocol import (
    Capabilities,
    DeliveryPartialError,
    EngineError,
    ModelUnknownError,
)
from dev_org.agents.session_steer import SessionSteer
from dev_org.state.models import Event

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Mapping
    from pathlib import Path

    from acp.client.connection import ClientSideConnection

    from dev_org.state.models import Attempt, Checkpoint, Task

#: The pinned engine/adapter version pairs (section 4.1: registered together).
#: OpenCode 2.4.3 fixes the ACP hang that left deliveries idle ("Free usage
#: limit" was a symptom of the old 2.0.29 falling back to free; the hang was
#: the engine not answering its session).
OPENCODE_VERSION = "2.4.3"
HERMES_VERSION = "0.21.3"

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
        #: Observed working-tree progress per task id, recorded while the
        #: adapter waits. follow_run reads this journal; it never fabricates.
        self._progress: dict[str, list[dict[str, object]]] = {}  #: task_id -> snapshots
        #: The run identity of the attempt this adapter is delivering (issue
        #: #193). Set when a delivery/attempt starts; carried on every event
        #: the adapter records so the durable log attributes that attempt's
        #: history to its own run instead of sharing the task's id.
        self._current_attempt_id: str | None = None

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

    def _engine_environment(self) -> dict[str, str]:
        """The spawned engine's environment: the owner mark plus the settings' key.

        Only what the settings named enters the child's environment. The ACP
        SDK already trims the environment to a few base variables, and this
        dict adds exactly the settings' platform key — never an ambient
        ``OPENAI_API_KEY``, so a foreign credential in the caller's
        environment cannot leak into the delivery session (ADR-DEV-025,
        t-GH-436).
        """
        env = {OWNER_ENV: str(os.getpid())}
        env.update(self.engine_env)
        return env

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[ClientSideConnection]:
        """A connected, initialized ACP session with the agent subprocess."""
        async with spawn_agent_process(
            _Client(),
            self.command,
            *self.acp_args,
            env=self._engine_environment(),
            cwd="/tmp/opencode",
        ) as (
            conn,
            _process,
        ):
            await conn.initialize(protocol_version=1)
            yield conn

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

    # -- AgentAdapter contract -------------------------------------------

    def start_work(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> None:
        """Start one attempt; a repeated start must not create a second owner."""

        async def _start() -> None:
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
                prompt = f"Start task {task.id}: {task.title}\nMandate: {mandate}\nBudget: {budget}"
                await conn.prompt(
                    session_id=new.session_id, prompt=[TextContentBlock(type="text", text=prompt)]
                )

        asyncio.run(_start())

    def deliver_issue(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> str:
        """Run one delivery to completion in ``workspace``; return the commit sha.

        ACP engines write files but leave committing to a human, so this
        adapter owns the whole translation: it starts the session with the
        project's commit convention in the mandate, waits for the engine's
        work (the ACP follow_run channel is not built yet, so it polls the
        working tree), and commits leftover work itself rather than losing
        it. The one message dev-org writes is the fixed GIT-E10 one for that
        leftover commit (GIT-R4, GIT-R8); it never cuts or repairs an
        engine's own subject. The core never needs to know any of this
        (section 4.1).

        The ACP SDK's ``prompt()`` blocks until the session is finished, so
        the prompt runs as a background task on the same connection while
        ``_wait_and_commit`` polls and journals concurrently. Waiting for
        the prompt *before* polling was the root cause of stalled
        deliveries: the commit safety net never ran while the engine worked.
        """

        async def _deliver() -> str:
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
                text = f"Start task {task.id}: {task.title}\nMandate: {mandate}\nBudget: {budget}"
                prompt_task = asyncio.create_task(
                    conn.prompt(
                        session_id=new.session_id,
                        prompt=[TextContentBlock(type="text", text=text)],
                    )
                )
                return await self._wait_and_commit(
                    task=task, budget=budget, workspace=workspace, session_done=prompt_task
                )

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
            "When the work is complete, write the pull request's intent to "
            "`.dev-org/PR-INTENT.md` in the workspace: two to five plain "
            "sentences saying what this change is for and where it stood "
            "before, in words a newcomer could follow — no commit hashes, no "
            "file names up front, no AI phrasing. Do not commit that file; "
            "it stays untracked for the delivery to read."
        )

    async def _wait_and_commit(
        self,
        *,
        task: Task,
        budget: str,
        workspace: str,
        session_done: asyncio.Task[object] | None = None,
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
            return self._finalize(task, workspace, git, base_sha=base_sha, touched=touched)
        # The budget ran out while the engine was still working: the delivery
        # is partial, never finished-looking. The produced commit and any
        # leftover engine work are preserved, and the runner is told to open a
        # draft PR with a split request instead of closing the issue.
        return self._finalize(task, workspace, git, base_sha=base_sha, touched=touched, budget_reached=True)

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
    ) -> str:
        """The session is done: prefer the engine's commit, else commit leftover work.

        Returns the commit sha that ends the delivery. The engine's own
        commit is journaled here too, because the session may finish between
        polls — the final head is progress even if no poll saw it move. A
        clean tree at session end is "no change": nothing was produced.

        A delivery that is not complete is signalled as partial (issue #251):
        the budget ran out before the engine finished, or the engine committed
        but left uncommitted work behind. In either case the leftover engine
        work is committed first (only the files the engine named) so nothing
        is lost, then ``DeliveryPartial`` is raised with that head so the
        runner opens a draft PR rather than closing the issue.
        """
        final_head = git("rev-parse", "HEAD").strip()
        left_work = bool(git("status", "--porcelain").strip())
        if final_head != base_sha:
            self._record_commit(task, workspace, commit_sha=final_head)
            if left_work:
                self._commit_leftover(task, workspace, git, touched=touched, budget_reached=budget_reached)
            if budget_reached or left_work:
                raise DeliveryPartialError(
                    git("rev-parse", "HEAD").strip(),
                    reason=self._partial_reason(task, budget_reached=budget_reached),
                )
            return final_head
        if left_work:
            head = self._commit_leftover(task, workspace, git, touched=touched, budget_reached=budget_reached)
            if budget_reached:
                raise DeliveryPartialError(
                    head,
                    reason=self._partial_reason(task, budget_reached=True),
                )
            return head
        message = "engine made no change; nothing opened"
        raise EngineError(message)

    @staticmethod
    def _partial_reason(task: Task, *, budget_reached: bool) -> str:
        """A short reason for a partial delivery, for the draft PR body."""
        if budget_reached:
            return f"{task.id}: the delivery ran out of time before the issue was complete"
        return f"{task.id}: the engine committed but left uncommitted work behind"

    def _commit_leftover(
        self,
        task: Task,
        workspace: str,
        git: Callable[..., str],
        *,
        touched: set[str],
        budget_reached: bool,
    ) -> str:
        """Commit the engine's leftover work, staging only the files it named.

        Only the files the engine touched are staged — never ``git add -A``,
        which would sweep unrelated edits into the delivery (issue #251,
        DEL-R13). The message is the fixed GIT-E10 one (GIT-R8), written by
        dev-org under the fixed subject that ends with the branch's slug; the
        reason is ``ran out of its 30 minutes`` or ``ended in time``. An empty
        set with uncommitted work means the engine named nothing we can
        attribute to it, so nothing is committed and the delivery stops;
        attributing someone else's edits to the engine would be dishonest.
        """
        files = sorted(name for name in touched if name)
        if not files:
            msg = "uncommitted work remains but no engine-named file could be staged; nothing committed"
            raise EngineError(msg)
        git("add", *files)
        slug, _ = self._delivery_slug(git)
        git(
            "commit",
            "-m",
            _leftover_message(
                slug=slug, reason=self._leftover_reason(budget_reached=budget_reached), files=files
            ),
        )
        head = git("rev-parse", "HEAD").strip()
        self._record_commit(task, workspace, commit_sha=head)
        return head

    @staticmethod
    def _delivery_slug(git: Callable[..., str]) -> tuple[str, str]:
        """The branch's slug and its issue number, read off the delivery branch.

        A delivery branch is ``devorg/<issue>-<slug>`` (GIT-R1, GIT-E8); the
        slug is what the fixed GIT-E10 subject ends with, spaced (GIT-R8), so
        no two such pull requests share a title. A branch dev-org did not
        name this way (a person's branch, or a generation-1 form) has no such
        slug: it falls back to ``issue``, keeping the commit readable rather
        than failing the delivery.
        """
        branch = git("branch", "--show-current").strip()
        mark = "devorg/"
        if branch.startswith(mark):
            rest = branch[len(mark) :]
            # rest is "<number>-<slug>"; everything after the first hyphen is
            # the slug, with the number dropped (GIT-E8).
            if "-" in rest:
                number, slug = rest.split("-", 1)
                if number.isdigit() and slug:
                    return (slug.replace("-", " "), number)
        return ("issue", "")

    @staticmethod
    def _leftover_reason(*, budget_reached: bool) -> str:
        """The fixed reason sentence of the GIT-E10 leftover commit (GIT-R8)."""
        if budget_reached:
            return "ran out of its 30 minutes"
        return "ended in time"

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
    ) -> None:
        """Bind the adapter to the Hermes ACP command and the pinned version."""
        super().__init__(
            command=command,
            version=version,
            trace_path=trace_path,
            event_sink=event_sink,
            model=model,
            engine_env=engine_env,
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


def _leftover_message(*, slug: str, reason: str, files: list[str]) -> str:
    """The fixed GIT-E10 message dev-org writes over work the engine left (GIT-R8).

    This is dev-org's only self-written commit message (GIT-R4): the fixed
    text of GIT-E10, whose subject ends with the branch's slug (spaced) and
    whose reason is ``ran out of its 30 minutes`` or ``ended in time``. Only
    the slug, the reason, the count and the file paths change; everything
    else is fixed. The four delivery trailers (Issue, Attempt, Engine,
    Model) are appended afterwards, in the core, at push time (GIT-R7).

    ``slug`` is the branch slug, already spaced (``orders export``).
    """
    noun = "file" if len(files) == 1 else "files"
    return "\n".join(
        (
            f"chore: Keep unfinished work on {slug}",
            "",
            (
                f"The engine {reason}, and had not committed {len(files)} {noun} it changed. "
                "dev-org kept them here as they were, so that the work is not lost."
            ),
            "",
            (
                "dev-org wrote this message; no model did. The local checks run after this "
                "commit, and the pull request says how they went."
            ),
            "",
            "The details, for whoever maintains this:",
            *(f"- {path}" for path in files),
        )
    )


__all__ = [
    "HERMES_VERSION",
    "OPENCODE_VERSION",
    "OWNER_ENV",
    "AcpAdapter",
    "HermesApcAdapter",
    "OpenCodeApcAdapter",
]
