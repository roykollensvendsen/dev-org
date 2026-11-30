"""Real devorg- tmux sessions over the work view (issue #139).

The work view (#137) shows a "dev-org" group with colours, but only as
printed rows. An operator who runs ``tmux list-sessions`` still sees no
``devorg-*`` sessions, because dev-org's deliveries run as background ACP
processes with no tty. This service creates and updates one real
``devorg-<task>`` tmux session per active delivery, so the group is visible
in tmux itself — and attachable, like the math-quest sessions.

Design constraint: the ACP engine must keep stdio to the SDK, so it cannot
run inside a tmux pane. Each ``devorg-`` session is therefore a *view* of
the delivery (status, last progress, title), not the engine's own process.
The service talks to tmux through an injected runner, so it is testable
without a tmux server and never touches the ACP channel.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: How a tmux command answers: (exit code, combined output).
TmuxResult = tuple[int, str]


class TmuxSessions:
    """Create and update ``devorg-`` tmux sessions from work-view rows.

    ``run`` executes tmux commands and returns ``(returncode, output)``; it
    is injected so tests can fake it. Each active row becomes one session
    named ``devorg-<task>`` whose single window is titled with the
    delivery's status and last progress.

    A new session's pane runs ``view_command`` (a live view of the delivery,
    e.g. a ``dev-org follow`` loop) instead of an empty shell, so selecting
    the session shows the work — the engine itself stays on its stdio
    channel (ACP), so the pane is a view, never the engine's tty.
    """

    def __init__(
        self,
        *,
        run: Callable[[list[str]], TmuxResult] | None = None,
        view_command: str | None = None,
        history_command: str | None = None,
    ) -> None:
        """Bind the service to a tmux runner and the pane's live view command.

        ``view_command`` is the first pane's live view of the delivery (the
        work view). ``history_command`` is an optional second pane showing
        the engine's own session history for the task (issue #155): a
        template containing ``{task_id}`` is rendered per row, so selecting
        the session and switching panes shows the engine's transcript,
        scrollable back, while the engine keeps its stdio.
        """
        self.run = run or self._run
        self.view_command = view_command
        self.history_command = history_command

    def apply(self, rows: list[dict[str, object]]) -> list[str]:
        """Create or update one session per active row; return the names.

        A session already running is updated (its window retitled); a new
        one is created (its first pane runs the live view command, and when
        a history command is set, a second pane runs it for the row's
        task). The list of session names is returned so the caller can
        reconcile (mark or remove) sessions whose deliveries ended.
        """
        names: list[str] = []
        for row in rows:
            name = f"devorg-{row['task_id']}"
            status = str(row["status"])
            progress = str(row["last_verified_progress"] or "no verified progress yet")
            title = f"{name} [{status}] {progress}"
            if self._exists(name):
                self.run(["tmux", "rename-window", "-t", f"{name}:0", title])
            else:
                command = ["tmux", "new-session", "-d", "-s", name, "-n", title]
                if self.view_command:
                    command.append(self.view_command)
                self.run(command)
                if self.history_command:
                    rendered = self.history_command.replace("{task_id}", str(row["task_id"]))
                    self.run(
                        [
                            "tmux",
                            "split-window",
                            "-t",
                            f"{name}:0",
                            "-h",
                            rendered,
                        ]
                    )
            names.append(name)
        return names

    def _exists(self, name: str) -> bool:
        """Whether a tmux session with this name is running."""
        code, _ = self.run(["tmux", "has-session", "-t", name])
        return code == 0

    @staticmethod
    def _run(command: list[str]) -> TmuxResult:
        """Run one tmux command; an error is reported, never silent."""
        done = subprocess.run(  # noqa: S603 - tmux with our own arguments
            command, capture_output=True, text=True, check=False
        )
        return (done.returncode, done.stdout + done.stderr)


__all__ = ["TmuxResult", "TmuxSessions"]
