"""An engine that delivers an issue from inside a sandbox (issue #347, epic #198).

``SandboxEngine`` meets the core's one-method delivery contract,
``deliver_issue``, by driving a rented room through ``SandboxIO``: the
workspace's head is sent in as a git bundle, the agent runs in a clone with
the mandate on its input, the room packs its head as a bundle, and that
bundle comes back through the quarantine of ``providers.bundle_quarantine``
before the workspace moves to it. The room is ended whatever happened.

The core sees only the commit sha; it never knows a room was involved.
While the room works, a progress row is handed to ``progress`` at least
every ``PROGRESS_EVERY_S`` seconds as a trace-shaped ``sandbox.progress``
record, so the follow trace never goes quiet.
"""

from __future__ import annotations

import re
import tempfile
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.agents.protocol import EngineError
from dev_org.providers.bundle_quarantine import QuarantineRefusedError, git, take_back
from dev_org.providers.jobs import ROOM_BUNDLE, ROOM_CHECKOUT, bundle_commit

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.providers.sandbox_io import SandboxIO, SandboxSpec
    from dev_org.state.models import Attempt, Task

#: The most seconds between two progress rows while the room works.
PROGRESS_EVERY_S = 30

#: The seconds the hub's own git work may take: bundle out, clone, bundle back, fetch.
GIT_TIME_S = 4 * 120

#: Where the room leaves the bundle of its work.
ROOM_RESULT = "/work/result.bundle"

KEY_PREFIX = "devorg-engine-"


def budget_seconds(budget: str) -> int:
    """The seconds in a budget string such as ``1230s``; 1800 when unreadable."""
    found = re.fullmatch(r"\s*(\d+)\s*s?\s*", budget or "")
    return int(found.group(1)) if found else 1800


def fits_lease(*, engine_budget_s: int, check_s: int, lease_s: int) -> bool:
    """Whether the engine's budget, the checks and the git work end inside the lease."""
    return engine_budget_s + check_s + GIT_TIME_S < lease_s


class SandboxEngine:
    """Run the agent in a sandbox and hand the hub a quarantined commit."""

    engine_name = "sandbox"

    def __init__(
        self,
        *,
        sandbox: SandboxIO,
        spec: SandboxSpec,
        agent_argv: Sequence[str],
        event_sink: Callable[[dict[str, object]], None] | None = None,
        progress_every_s: float = PROGRESS_EVERY_S,
    ) -> None:
        """Bind the engine to a sandbox, the room to make, and the agent to run."""
        self.sandbox = sandbox
        self.spec = spec
        self.agent_argv = tuple(agent_argv)
        self.event_sink = event_sink
        self._run_ids: dict[str, object] = {}
        self.progress_every_s = progress_every_s

    def deliver_issue(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> str:
        """Deliver in a room and return the commit the workspace now stands on."""
        self._run_ids = {"task_id": getattr(task, "id", ""), "attempt_id": getattr(attempt, "id", "")}
        repo = Path(workspace)
        base = git(repo, "rev-parse", "HEAD").strip()
        name = getattr(attempt, "id", None) or uuid.uuid4().hex[:12]
        stop = threading.Event()
        beat = threading.Thread(target=self._beat, args=(stop,), daemon=True)
        beat.start()
        room = ""
        try:
            with tempfile.TemporaryDirectory(prefix="devorg-sandbox-") as tmp:
                out = bundle_commit(repo, base, Path(tmp) / "in.bundle")
                room = self.sandbox.create(spec=self.spec, idempotency_key=f"{KEY_PREFIX}{name}")
                self.progress(f"room {room} made")
                self._run_in_room(room, out, mandate, budget_seconds(budget))
                back = Path(tmp) / "out.bundle"
                self.sandbox.get(resource_id=room, remote=ROOM_RESULT, local=back)
                commit = take_back(repo, back, base=base, name=str(name))
            git(repo, "merge", "--ff-only", "--no-verify", commit)
            self.progress(f"commit {commit[:12]} taken back")
        except QuarantineRefusedError as error:
            msg = f"sandbox result refused: {error}"
            raise EngineError(msg) from None
        else:
            return commit
        finally:
            stop.set()
            if room:
                self.sandbox.end(room)

    def _run_in_room(self, room: str, bundle: Path, mandate: str, budget_s: int) -> None:
        self.sandbox.put(resource_id=room, local=bundle, remote=ROOM_BUNDLE)
        steps = (
            (
                ("git", "clone", "--quiet", "--branch", "job", ROOM_BUNDLE, ROOM_CHECKOUT),
                "",
                b"",
                GIT_TIME_S // 4,
            ),
            (self.agent_argv, ROOM_CHECKOUT, mandate.encode(), budget_s),
            (("git", "bundle", "create", ROOM_RESULT, "HEAD"), ROOM_CHECKOUT, b"", GIT_TIME_S // 4),
        )
        for argv, cwd, stdin, timeout_s in steps:
            done = self.sandbox.exec(resource_id=room, argv=argv, timeout_s=timeout_s, cwd=cwd, stdin=stdin)
            if done.exit_code != 0 or done.timed_out:
                msg = f"sandbox step {argv[0]} ended with {done.exit_code}: {done.output_tail[-300:]}"
                raise EngineError(msg)

    def progress(self, detail: str) -> None:
        """Write one ``sandbox.progress`` row to the trace, best-effort."""
        if self.event_sink is None:
            return
        record = {"event": "sandbox.progress", **self._run_ids, "detail": detail}
        record["occurred_at"] = datetime.now(UTC).isoformat()
        try:
            self.event_sink(record)
        except OSError, ValueError, TypeError:
            return

    def _beat(self, stop: threading.Event) -> None:
        while not stop.wait(self.progress_every_s):
            self.progress("sandbox still working")


__all__ = ["GIT_TIME_S", "PROGRESS_EVERY_S", "SandboxEngine", "budget_seconds", "fits_lease"]
