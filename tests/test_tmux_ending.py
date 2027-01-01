"""An ended delivery's view session goes with it (issue #1302).

On 17 December the view session ``devorg-t-GH-1250`` outlived its delivery:
removal ran only when another delivery started, and a loop with a stop request
starts none. The delivery entry now removes its own view when its run is over,
and a removal that fails is written to the trace as ``tmux.session_left``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from test_delivery_entry import _entry, _RecordingRunner

from dev_org import cli
from dev_org.core.run.sessions import tmux_ending
from dev_org.core.run.sessions.tmux import TmuxSessions
from dev_org.foundation.state import forms
from dev_org.service import settings

if TYPE_CHECKING:
    import pathlib

    import pytest


def test_a_removed_view_writes_nothing() -> None:
    """A view that is gone (or was never there) journals no event."""
    journal: list[dict[str, object]] = []
    names: list[str] = []

    def remove(name: str) -> str | None:
        names.append(name)
        return None

    assert tmux_ending.remove_ended_view("t-GH-1250", remove=remove, journal=journal.append) is None
    assert names == ["devorg-t-GH-1250"]
    assert journal == []


def test_a_failed_removal_writes_session_left_with_the_name() -> None:
    """A removal that fails writes ``tmux.session_left`` naming the session."""
    journal: list[dict[str, object]] = []
    why = tmux_ending.remove_ended_view(
        "t-GH-1250", remove=lambda _name: "server busy", journal=journal.append
    )
    assert why == "server busy"
    assert [record["event_type"] for record in journal] == ["tmux.session_left"]
    payload = journal[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["session"] == "devorg-t-GH-1250"
    assert payload["why"] == "server busy"


def test_a_raising_removal_is_written_and_never_raised() -> None:
    """A tmux that cannot even run counts as a failed removal, never an error."""
    journal: list[dict[str, object]] = []

    def remove(_name: str) -> str | None:
        missing = "tmux"
        raise FileNotFoundError(missing)

    assert tmux_ending.remove_ended_view("t-GH-9", remove=remove, journal=journal.append)
    assert journal[0]["event_type"] == "tmux.session_left"


def _fake_tmux(owned: str, *, kill_code: int = 0, still_there: bool = False):
    """A tmux runner double: answers the ownership read, kill, and has-session."""
    calls: list[list[str]] = []

    def run(command: list[str]) -> tuple[int, str]:
        calls.append(command)
        if "display-message" in command:
            return (0, owned + "\n") if owned else (1, "can't find session")
        if "kill-session" in command:
            return (kill_code, "" if kill_code == 0 else "lost server")
        if "has-session" in command:
            return (0 if still_there else 1, "")
        return (0, "")

    return run, calls


def test_only_dev_orgs_own_view_is_removed() -> None:
    """An owned session is killed; an operator's session of the same name is not."""
    run, calls = _fake_tmux("1")
    assert TmuxSessions(run=run).remove_ended("devorg-t-GH-1250") is None
    assert ["tmux", "kill-session", "-t", "=devorg-t-GH-1250"] in calls

    run, calls = _fake_tmux("")
    assert TmuxSessions(run=run).remove_ended("devorg-t-GH-1250") is None
    assert not any("kill-session" in call for call in calls)


def test_a_kill_that_leaves_the_session_reports_why() -> None:
    """A kill that fails while the session still runs returns tmux's reason."""
    run, _calls = _fake_tmux("1", kill_code=1, still_there=True)
    assert TmuxSessions(run=run).remove_ended("devorg-t-GH-1250") == "lost server"


def test_the_view_is_removed_at_the_end_under_a_stop_request(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A delivery that ends while the loop has a stop request still removes its view."""
    marker = forms.loop_stop_path()
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("operator\n", encoding="utf-8")
    removed: list[str] = []

    def remove(name: str) -> str | None:
        removed.append(name)
        return None

    monkeypatch.setattr(tmux_ending, "real_remover", lambda: remove)
    monkeypatch.setattr(tmux_ending, "real_present", lambda: lambda: True)
    args, _captured, _ = _entry(monkeypatch, tmp_path, runner=_RecordingRunner)
    monkeypatch.setattr(settings, "engine_model", lambda: "engy/model")

    assert cli._run_delivery(args, external_id="GH-1250") == 0  # noqa: SLF001 - the entry itself
    assert marker.exists()  # the stop request stands; the delivery does not wait on it
    assert removed == ["devorg-t-GH-1250"]
