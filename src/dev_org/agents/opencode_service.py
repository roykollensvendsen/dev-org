"""The concrete OpenCode service launcher (t-GH-531).

Dev-org's engine sessions and operator steers reach the running OpenCode
session through the background OpenCode service the engine registers
(``~/.local/state/opencode/service.json``; see :mod:`dev_org.agents.session_steer`).
That service reads ``opencode.jsonc`` when it starts, which is exactly why it
must be restarted to pick up a changed configuration or a new OpenCode version:
``dev-org start`` (the ``start`` phase) brings it back up inside the safe
window, and ``dev-org restart`` does the same after an upgrade.

This adapter is the concrete engine adapter for that service (ADR-DEV-011): it
is the only place that names the ``opencode serve --service`` command, and it
runs it inside dev-org's own pty (a tmux session dev-org owns) so the service
persists after the command exits. The core lifecycle depends only on the
*start guard* this adapter offers, never on how OpenCode's service starts
(ADR-DEV-012). The operator's own interactive OpenCode session is never
touched: the service runs on dev-org's own session, and the start guard makes
starting twice a no-op instead of a second service.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Callable

#: The name of the tmux session dev-org runs its OpenCode service in, so it
#: persists apart from the operator's own sessions and never collides with a
#: ``devorg-<task>`` delivery view or the ``devorg`` overview session
#: (TMUX-R1). It is dev-org's own session; the ACP engine's stdio is never
#: placed in the operator's terminal.
DEVORG_SERVICE_SESSION = "devorg-serve"

#: How a tmux run answers: (exit code, output). Injected by tests.
RunResult = tuple[int, str]


@runtime_checkable
class ServiceGuard(Protocol):
    """What the lifecycle needs from a service start: idempotence (t-GH-531).

    ``ensure_started`` returns the running service's name (whether it was just
    started or was already up) or None on failure. The core never knows how to
    tell "already up" from "just started" — that distinction is this adapter's
    start guard — it only cares that a repeated start never double-starts the
    service.
    """

    def ensure_started(self) -> str | None:
        """Confirm one service is up; a repeated call must not double-start."""
        ...


class OpenCodeServiceLauncher:
    """Start the OpenCode background service in dev-org's own pty, idempotently.

    ``run`` is an injected tmux runner (so tests can fake it); ``command`` is
    the engine's service command with its arguments. The start guard is the
    same idea as the watch's single-instance guard: if the ``devorg-serve``
    session already exists and its pane is running the service, a start does
    nothing and still reports the service as up, so ``dev-org start`` twice
    never double-starts the service.
    """

    def __init__(
        self,
        *,
        command: str = "opencode",
        run: Callable[[list[str]], RunResult] | None = None,
        session: str = DEVORG_SERVICE_SESSION,
    ) -> None:
        """Bind the launcher to the engine command and the tmux runner."""
        self.command = command
        self.run = run or self._run
        self.session = session

    def ensure_started(self) -> str | None:
        """Confirm the service session exists and runs the service; start if absent.

        The service runs ``opencode serve --service`` inside the ``devorg-serve``
        tmux session (the pty daemon), detached, so it reads ``opencode.jsonc``
        at start and keeps running while the command that started it exits. A
        session that is already up is left alone and reported (the start guard).
        ``None`` when the session is absent and cannot be created — the concrete
        reason is surfaced by the caller, never guessed here.
        """
        if self._service_is_up():
            return self.session
        code, _out = self.run(
            [
                "tmux",
                "new-session",
                "-d",
                "-s",
                self.session,
                f"{self.command} serve --service",
            ]
        )
        if code != 0:
            return None
        if not self._service_is_up():
            return None
        return self.session

    def _service_is_up(self) -> bool:
        """Whether the service session exists (its pane runs the engine)."""
        code, _out = self.run(["tmux", "has-session", "-t", f"={self.session}"])
        return code == 0

    @staticmethod
    def _run(command: list[str]) -> RunResult:
        """Run one tmux command; an error is reported, never silent."""
        done = subprocess.run(  # noqa: S603 - tmux with our own arguments
            command, capture_output=True, text=True, check=False
        )
        return (done.returncode, done.stdout + done.stderr)


__all__ = ["DEVORG_SERVICE_SESSION", "OpenCodeServiceLauncher", "ServiceGuard"]
