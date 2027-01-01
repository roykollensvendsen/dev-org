"""An engine that delivers an issue from inside a rented sandbox (issue #347).

``SandboxEngine`` meets the same one-method delivery contract as every other
engine, ``deliver_issue``, so ``DeliveryRunner`` stays unchanged. It sends
the hub's workspace into a sandbox as a git bundle, runs the engine command
there, takes a bundle back through the quarantine of ``sandbox_quarantine``,
and moves the hub's workspace onto the returned commit. An engine that failed
or ran out of time may still send work back; that is a partial delivery. Which engine a
delivery runs on stays the caller's choice (ADR-DEV-012).

While the engine runs, a progress row reaches the trace at least every
``PROGRESS_EVERY_S`` seconds, so a long sandbox run never looks dead. The
engine's budget plus the checks' and git's time must fit under the lease,
or the engine refuses to be built.
"""

from __future__ import annotations

import contextlib
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as StillRunning
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.agents.sandbox.room import LEFTOVER_FILE, OUT_OF_TIME, WORK_HERE_RULE
from dev_org.adapters.agents.sandbox_quarantine import git, take_bundle
from dev_org.model.contracts.adapter_contracts.engine import REPORT_PATH, DeliveryPartialError, EngineError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.adapters.machines.providers.sandbox_io import ExecResult, SandboxIO, SandboxSpec
    from dev_org.foundation.state.models import Attempt, Task

#: The longest gap issue #347 allows between two progress rows, in seconds.
MAX_PROGRESS_GAP_S = 60.0

#: The gap this engine keeps between two progress rows, in seconds.
PROGRESS_EVERY_S = 30.0

#: How much of a failed command's last output its error keeps, in characters.
ERROR_TAIL = 1500

#: Where the bundles sit inside the sandbox.
IN_BUNDLE = "in.bundle"
OUT_BUNDLE = "out.bundle"
#: The mandate the engine command reads beside the bundle.
MANDATE = "mandate.md"


@dataclass(frozen=True)
class SandboxTimes:
    """The seconds one sandbox delivery may spend, and the lease they must fit."""

    lease_s: int
    engine_s: int
    checks_s: int
    git_s: int
    progress_s: float = PROGRESS_EVERY_S

    def __post_init__(self) -> None:
        """Refuse times whose sum does not fit under the lease, or a long progress gap."""
        if not 0 < self.progress_s <= MAX_PROGRESS_GAP_S:
            msg = f"progress rows must come at least every {MAX_PROGRESS_GAP_S:.0f} seconds"
            raise ValueError(msg)
        total = self.engine_s + self.checks_s + self.git_s
        if total >= self.lease_s:
            msg = f"engine {self.engine_s}s + checks {self.checks_s}s + git {self.git_s}s = {total}s"
            msg = f"{msg}, not under the {self.lease_s}s lease"
            raise ValueError(msg)


@dataclass(frozen=True)
class RoomFiles:
    """The files a room needs beside the bundle, by their names in the room.

    ``sent`` are files of the hub, so a key goes in by file and never by
    argument; ``written`` are texts. ``mandate`` and ``report`` name where the
    engine reads its mandate and leaves its report; an empty ``report`` means none.
    """

    sent: Mapping[str, Path] = field(default_factory=dict)
    written: Mapping[str, str] = field(default_factory=dict)
    mandate: str = MANDATE
    report: str = ""


def _leftover_message(here: Path, task: Task, attempt: Attempt) -> str:
    """The message for what an engine left uncommitted (GIT-R8); the room adds the paths."""
    branch = git(here, "rev-parse", "--abbrev-ref", "HEAD")
    slug = re.sub(r"^devorg/[0-9]+-", "", branch).replace("-", " ")
    issue = re.search(r"(\d+)$", task.external_id or task.id)
    named = f"issue #{issue.group(1)}" if issue else task.id
    return (
        f"chore: Keep unfinished work on {slug}\n\n"
        f"Attempt {attempt.id}\n"
        f"on {named} ended before the engine had committed every file\n"
        "it changed. dev-org kept them here as they were, so that the work\n"
        "is not lost.\n\n"
        "dev-org wrote this message; no model did. The local checks run after\n"
        "this commit, and the pull request says how they went.\n\n"
        "The details, for whoever maintains this:\n"
    )


class SandboxEngine:
    """Deliver an issue by running an engine command inside a sandbox."""

    engine_name = "sandbox"

    def __init__(
        self,
        *,
        sandbox: SandboxIO,
        spec: SandboxSpec,
        command: Sequence[str],
        times: SandboxTimes,
        trace: Callable[[dict[str, object]], None],
    ) -> None:
        """Keep the sandbox, the room's spec, the command, its times and the trace."""
        self.sandbox, self.spec, self.command = sandbox, spec, tuple(command)
        self.times, self.trace = times, trace
        #: The caller names a room's files here when it needs more than the bundle.
        self.files = RoomFiles()

    def session_usage(self) -> None:
        """A sandbox run reports no token usage of its own."""

    def deliver_issue(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> str:
        """Run the engine in a sandbox and move ``workspace`` onto its commit.

        Work an engine left when it failed or ran out of time is kept the same
        way, and then told as partial.
        """
        del budget
        here = Path(workspace)
        base = git(here, "rev-parse", "HEAD")
        room = self.sandbox.create(spec=self.spec, idempotency_key=f"devorg-{attempt.id}")
        try:
            with tempfile.TemporaryDirectory(prefix="devorg-sandbox-") as scratch:
                texts = {
                    self.files.mandate: f"{mandate}\n\n{WORK_HERE_RULE}\n",
                    LEFTOVER_FILE: _leftover_message(here, task, attempt),
                }
                self._send_files(room, Path(scratch), texts)
                commit, cut_short = self._run_in(room, here, Path(scratch), base=base, task_id=task.id)
        except BaseException as failure:
            self._end_after(room, failure)
            raise
        self.sandbox.end(room)
        git(here, "merge", "--ff-only", "--quiet", commit)
        if cut_short:
            raise DeliveryPartialError(commit, reason=f"{task.id}: {cut_short}")
        return commit

    def _end_after(self, room: str, failure: BaseException) -> None:
        """End the room of a failed delivery; a failure to end it is named after the delivery's own."""
        try:
            self.sandbox.end(room)
        except Exception as problem:
            also = f"removing the machine {room} failed too: {problem}"
            failure.add_note(also)
            if isinstance(failure, Exception):  # anything else is a stop, and stays one
                msg = f"{failure}; then {also}"
                raise EngineError(msg) from problem

    def _send_files(self, room: str, scratch: Path, own: Mapping[str, str]) -> None:
        """Send the room's files in, always this delivery's ``own``: without a mandate it works blind."""
        texts = {**self.files.written, **own}
        for name, text in texts.items():
            (scratch / name).write_text(text, encoding="utf-8")
        files = {name: scratch / name for name in texts} | dict(self.files.sent)
        for name, local in files.items():
            self.sandbox.put(resource_id=room, local=local, remote=name)

    def _take_report(self, room: str, here: Path) -> None:
        """Put the engine's report where the delivery reads it; it is the engine's claim only."""
        if self.files.report:
            place = here / REPORT_PATH
            place.parent.mkdir(parents=True, exist_ok=True)
            self.sandbox.get(resource_id=room, remote=self.files.report, local=place)

    def _run_in(self, room: str, here: Path, scratch: Path, *, base: str, task_id: str) -> tuple[str, str]:
        """Send the bundle in, run the engine, take its commit back, and say why it was cut short, if so."""
        sent = scratch / IN_BUNDLE
        git(here, "bundle", "create", "--quiet", str(sent), "HEAD")
        self.sandbox.put(resource_id=room, local=sent, remote=IN_BUNDLE)
        done = self._exec_with_progress(room, task_id)
        back = scratch / OUT_BUNDLE
        take = partial(take_bundle, here, back, base=base, quarantine=f"refs/quarantine/{task_id}")
        if done.exit_code != 0:
            commit = self._take_unfinished(room, back, done, take)
            with contextlib.suppress(Exception):  # the work is kept even when its report is not
                self._take_report(room, here)
            return commit, self._cut_short(room, task_id, done)
        self.sandbox.get(resource_id=room, remote=OUT_BUNDLE, local=back)
        commit = take()
        self._take_report(room, here)
        return commit, ""

    def _take_unfinished(self, room: str, back: Path, done: ExecResult, take: Callable[[], str]) -> str:
        """The commit a stopped engine left; with no work back, the engine's own failure is raised."""
        msg = f"the engine in the sandbox ended with {done.exit_code}: {done.output_tail[-ERROR_TAIL:]}"
        try:
            self.sandbox.get(resource_id=room, remote=OUT_BUNDLE, local=back)
        except Exception as nothing_back:  # each sandbox has its own error for a file that is not there
            raise EngineError(msg) from nothing_back
        try:
            return take()
        except EngineError as refused:
            msg = f"{msg}; no work was kept: {refused}"
            raise EngineError(msg) from refused

    def _cut_short(self, room: str, task_id: str, done: ExecResult) -> str:
        """Why the engine stopped before it was done, also written in the delivery's trace."""
        why = "the engine ran out of time" if done.exit_code == OUT_OF_TIME else "the engine failed"
        reason = f"{why} (exit {done.exit_code})"
        self.trace({"kind": "sandbox.engine_stopped", "task": task_id, "room": room, "reason": reason})
        return reason

    def _exec_with_progress(self, room: str, task_id: str) -> ExecResult:
        """Run the engine command, writing a progress row while it runs.

        A delivery that is stopped does not wait for the command: its caller
        ends the machine, and the command with it.
        """
        gap = self.times.progress_s
        pool = ThreadPoolExecutor(max_workers=1)
        try:
            running = pool.submit(
                self.sandbox.exec, resource_id=room, argv=self.command, timeout_s=self.times.engine_s
            )
            waited = 0.0
            while True:
                try:
                    return running.result(timeout=gap)
                except StillRunning:
                    waited += gap
                    self.trace(
                        {"kind": "sandbox.progress", "task": task_id, "room": room, "waited_s": waited}
                    )
        finally:
            pool.shutdown(wait=False)


__all__ = [
    "ERROR_TAIL",
    "IN_BUNDLE",
    "MANDATE",
    "MAX_PROGRESS_GAP_S",
    "OUT_BUNDLE",
    "PROGRESS_EVERY_S",
    "RoomFiles",
    "SandboxEngine",
    "SandboxTimes",
]
