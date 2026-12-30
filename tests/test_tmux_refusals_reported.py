"""A rename or removal tmux refuses is reported, and nothing stops (TMUX-R30, issue #6044).

Every test scripts tmux's answers, so no session starts, stops or changes.
"""

from __future__ import annotations

from dev_org.core.tmux import TmuxSessions

_REFUSED = "server says no"


class ScriptedTmux:
    """A tmux whose sessions are all dev-org's own, refusing the commands it is told to."""

    def __init__(self, *sessions: str, refuse: tuple[tuple[str, str], ...]) -> None:
        """Hold ``sessions``; ``refuse`` pairs a tmux subcommand with the target it refuses."""
        self.sessions = list(sessions)
        self.refuse = refuse
        self.renamed: list[str] = []

    def run(self, command: list[str]) -> tuple[int, str]:
        """Answer one tmux command, with or without a named server in front."""
        words = command[3:] if command[1] == "-L" else command[1:]
        verb = words[0]
        target = words[words.index("-t") + 1] if "-t" in words else ""
        if (verb, target) in self.refuse:
            return 1, f"{_REFUSED}\n"
        if verb == "has-session":
            return (0, "") if target in self.sessions else (1, "no session")
        if verb == "list-sessions":
            return 0, "".join(f"{name} 1\n" for name in self.sessions)
        if verb == "kill-session":
            self.sessions.remove(target)
        if verb == "rename-window":
            self.renamed.append(target)
        return 0, "0dev-org follow" if verb == "display-message" else ""


def _row(task_id: str) -> dict[str, object]:
    """One running delivery as the work view shows it."""
    return {"task_id": task_id, "status": "running", "title": "T"}


def test_a_refused_rename_is_reported_and_the_rest_put_in_order() -> None:
    """One line names the session and tmux's words; the next session gets its title."""
    tmux = ScriptedTmux("devorg-t-1", "devorg-t-2", refuse=(("rename-window", "devorg-t-1:0"),))

    names, diagnostics = TmuxSessions(run=tmux.run).apply([_row("t-1"), _row("t-2")])

    assert names == ["devorg-t-1", "devorg-t-2"]
    assert diagnostics == [f"devorg-t-1: cannot rename window: {_REFUSED}"]
    assert tmux.renamed == ["devorg-t-2:0"]


def test_a_refused_removal_is_reported_and_not_counted() -> None:
    """Only the session that went is counted; one line names the other and tmux's words."""
    tmux = ScriptedTmux("devorg-t-1", "devorg-t-2", refuse=(("kill-session", "devorg-t-1"),))

    removed, diagnostics = TmuxSessions(run=tmux.run).remove_stale([])

    assert removed == ["devorg-t-2"]
    assert diagnostics == [f"devorg-t-1: cannot remove session: {_REFUSED}"]
    assert tmux.sessions == ["devorg-t-1"]
