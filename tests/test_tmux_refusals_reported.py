"""A rename or removal tmux refuses is reported, and nothing stops (TMUX-R30, issue #6044).

Every test scripts tmux's answers, so no session starts, stops or changes.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.core.run.sessions.tmux import TmuxSessions
from dev_org.entries.commands import tmux as tmux_command
from dev_org.service import settings
from dev_org.service.loop import service, tmux_view

if TYPE_CHECKING:
    import pathlib

    import pytest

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
        # every target is exact (``=name``, TMUX-R26); the script keys on the bare name.
        target = words[words.index("-t") + 1].removeprefix("=") if "-t" in words else ""
        if (verb, target) in self.refuse:
            return 1, f"{_REFUSED}\n"
        if target.split(":")[0] == "devorg" or verb == "show-options":
            return 0, "1"  # the operator asked: the one ``devorg`` session is open and marked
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


def _script(monkeypatch: pytest.MonkeyPatch, home: pathlib.Path) -> ScriptedTmux:
    """Put a tmux that refuses one rename and one removal behind every dev-org call."""
    refuse = (("rename-window", "devorg-t-1:0"), ("kill-session", "devorg-t-8"))
    tmux = ScriptedTmux("devorg-t-1", "devorg-t-8", "devorg-t-9", refuse=refuse)
    for module in (tmux_view, service):
        monkeypatch.setattr(module, "TmuxSessions", lambda **kw: TmuxSessions(run=tmux.run, **kw))
    monkeypatch.setattr(settings, "CONFIG_DIR", home)
    monkeypatch.setattr(tmux_command, "tmux_available", lambda: True)
    monkeypatch.setattr(tmux_view, "tmux_available", lambda: True)
    return tmux


def test_a_start_and_apply_print_refusals_and_carry_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A delivery start and ``tmux --apply`` say both refusals on stderr and finish the rest."""
    rename = f"dev-org tmux: devorg-t-1: cannot rename window: {_REFUSED}"
    removal = f"dev-org tmux: devorg-t-8: cannot remove session: {_REFUSED}"

    tmux = _script(monkeypatch, tmp_path)
    assert tmux_view.apply_tmux_view(start={"task_id": "t-1"}) == ["devorg-t-1"]
    lines = capsys.readouterr().err.splitlines()
    assert (lines.count(rename), lines.count(removal)) == (1, 1)
    assert tmux.sessions == ["devorg-t-1", "devorg-t-8"]

    tmux = _script(monkeypatch, tmp_path)
    line = {"event_type": "task.progress", "task_id": "t-1", "attempt_id": "a-1", "title": "T", "payload": {}}
    (tmp_path / "follow.jsonl").write_text(json.dumps(line) + "\n", encoding="utf-8")
    assert cli.main(["tmux", "--apply"]) == 0
    shown = capsys.readouterr()
    lines = shown.err.splitlines()
    assert (lines.count(rename), lines.count(removal)) == (1, 1)
    assert "created/updated 1 session(s): devorg-t-1" in shown.out
    assert tmux.sessions == ["devorg-t-1", "devorg-t-8"]


def test_apply_with_an_empty_log_counts_only_what_went(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no delivery in the log, the clean-up names the session that stayed."""
    _script(monkeypatch, tmp_path)

    assert cli.main(["tmux", "--apply"]) == 0

    shown = capsys.readouterr()
    assert shown.out == "dev-org tmux: removed 2 ended delivery session(s).\n"
    assert shown.err == f"dev-org tmux: devorg-t-8: cannot remove session: {_REFUSED}\n"
