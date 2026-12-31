"""A delivery window's name never changes and never carries state (TMUX-R4, issue #6006).

The operator's own key bindings and scripts find a window by its name, so a
name that changes, or that says ``running`` one moment and ``done`` the next,
breaks them. The state belongs in the window's options and the status line's
mark instead.

These tests play one delivery from its start to its merge against a tmux
server the test started itself. Each step adds the delivery's next event to
the log, runs the loop's own tmux tick, writes the state and the need onto the
window's options, and reads the window's name back from tmux.
"""

from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org import tmux_view
from dev_org.core.log import LogRecord
from dev_org.core.tmux import DEVORG, TmuxSessions, live, own
from dev_org.core.tmux.names import OWNED_MARK
from dev_org.core.views import issue_state
from dev_org.loop_wiring import tmux as loop_tmux

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

_ISSUE = 42
_START = datetime(2026, 12, 30, 9, 0, tzinfo=UTC)

#: The loop's tick, and the path that opens a starting delivery's window.
_TICK = "_tmux_tick"
_START_WINDOW = "_ensure_tmux_frame"

#: The state words of the vocabulary, plus the words a delivery's end is told in.
_STATE_WORDS = (*issue_state.MARKS, "merged", "starting", "stopped", "refused", "blocked")

#: One delivery from start to merge: each step's event type and its payload.
_STEPS: tuple[tuple[str, dict[str, object]], ...] = (
    ("delivery.started", {"external_id": f"GH-{_ISSUE}"}),
    ("session.started", {}),
    ("task.progress", {"text": "wrote the test"}),
    ("operator.asked", {"kind": "question"}),
    ("operator.answered", {"asked_event": "e-4"}),
    ("pr.opened", {"number": 7}),
    ("pr.checks", {"state": "pending"}),
    ("pr.checks", {"state": "success"}),
    ("pr.merged", {"number": 7}),
)

#: The step at which the delivery asks the operator a question, counted from 1.
_ASKED = 4


@dataclass
class _Server:
    """A private tmux server on its own socket, and a runner that only reaches it."""

    socket: str
    env: dict[str, str]
    sent: list[list[str]] = field(default_factory=list)

    def run(self, command: list[str]) -> tuple[int, str]:
        """Run one tmux command on this server, whatever server the caller named."""
        rest = command[3:] if command[1:2] == ["-L"] else command[1:]
        words = ["tmux", "-S", self.socket, *rest]
        self.sent.append(words)
        done = subprocess.run(words, capture_output=True, text=True, env=self.env, check=False)
        return done.returncode, done.stdout + done.stderr

    def window_field(self, issue: int, name: str) -> str | None:
        """One format field of the window marked with ``issue``, or None when it is gone."""
        fmt = f"#{{@devorg_issue}}|#{{{name}}}"
        code, out = self.run(["tmux", "list-windows", "-t", f"={DEVORG}", "-F", fmt])
        assert code == 0, out
        values = [line.split("|", 1)[1] for line in out.splitlines() if line.startswith(f"{issue}|")]
        assert len(values) <= 1, f"issue {issue} has more than one window: {values}"
        return values[0] if values else None


@pytest.fixture
def server() -> Iterator[_Server]:
    """A tmux server this test started itself, never the operator's (TMUX-R27).

    A socket's path has a short length limit, so the socket lives in a short
    folder of the system's temporary folder rather than under ``tmp_path``.
    """
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    folder = tempfile.mkdtemp(prefix="dvn-", dir=os.sep + "tmp")
    env = {**os.environ, "TMUX_TMPDIR": folder}
    env.pop("TMUX", None)
    env.pop("TMUX_PANE", None)
    private = _Server(socket=str(pathlib.Path(folder) / "names.sock"), env=env)
    # The operator opened the session by asking (TMUX-R32): dev-org made it, so
    # the session and its first window carry dev-org's mark (TMUX-R25). An
    # unmarked first window is the operator's own and is never taken over.
    first = ["tmux", "new-session", "-d", "-P", "-F", "#{window_id}", "-s", DEVORG, "-n", "status"]
    code, out = private.run(first)
    assert code == 0, f"cannot start a private tmux server: {out.strip()}"
    assert own.mark_owned(private.run, out.strip()) is None
    private.run(["tmux", "set-option", "-t", DEVORG, "@devorg", OWNED_MARK])
    yield private
    private.run(["tmux", "kill-server"])
    shutil.rmtree(folder, ignore_errors=True)


def _record(seq: int, event_type: str, payload: dict[str, object]) -> LogRecord:
    """One event of the delivery, a minute after the one before it."""
    return LogRecord(
        schema="dev-org.event.v1",
        seq=seq,
        event_id=f"e-{seq}",
        event_type=event_type,
        occurred_at=(_START + timedelta(minutes=seq)).isoformat(),
        recorded_at=None,
        project="p",
        issue=_ISSUE,
        attempt=1,
        source="loop",
        claimed=(),
        causation_id=None,
        payload=payload,
        ids={},
        word="",
        text="",
        details=(),
    )


def _wire_loop(
    server: _Server, monkeypatch: pytest.MonkeyPatch, records: list[LogRecord], claims: pathlib.Path
) -> None:
    """Point the loop's tick and a delivery's start at the private server and the played log."""

    def build(**kwargs: object) -> TmuxSessions:
        return TmuxSessions(run=server.run, **kwargs)  # type: ignore[arg-type]

    now = _START + timedelta(minutes=len(_STEPS) + 1)
    monkeypatch.setattr(loop_tmux, "TmuxSessions", build)
    monkeypatch.setattr(tmux_view, "TmuxSessions", build)
    monkeypatch.setattr(tmux_view, "overview_view_command", lambda: "sleep 600")
    monkeypatch.setattr(tmux_view, "log_window_command", lambda: "sleep 600")
    monkeypatch.setattr(loop_tmux, "_tmux_server_up", lambda: True)
    monkeypatch.setattr(loop_tmux, "_tmux_tick_issues", lambda: live.live_issues(records, claims, now=now))


def _draw_state(server: _Server, records: list[LogRecord]) -> str:
    """Write the delivery's state and need onto its window's options; return the state."""
    service = TmuxSessions(run=server.run)
    window_id = service.delivery_window_id(_ISSUE)
    assert window_id is not None, "the delivery has no window"
    read_at = _START + timedelta(minutes=len(records))
    state = issue_state.issue_state(records, read_at=read_at)
    mark = issue_state.issue_mark(records, read_at=read_at)
    target = f"{DEVORG}:{window_id}"
    assert service.write_window_drawn(target, state, mark, drawn_at=1796200260) == []
    assert service.apply_delivery_needs(target, records, _ISSUE, read_at=read_at) == []
    return state


def _play(
    server: _Server,
    monkeypatch: pytest.MonkeyPatch,
    claims: pathlib.Path,
    after_step: Callable[[int], None] = lambda _step: None,
) -> list[tuple[str, str | None]]:
    """Play the delivery step by step; return each step's state and the window's name."""
    records: list[LogRecord] = []
    _wire_loop(server, monkeypatch, records, claims)
    start: Callable[[dict[str, object]], list[str]] = getattr(tmux_view, _START_WINDOW)
    tick: Callable[[], None] = getattr(loop_tmux, _TICK)
    seen: list[tuple[str, str | None]] = []
    for seq, (event_type, payload) in enumerate(_STEPS, start=1):
        records.append(_record(seq, event_type, payload))
        if event_type == "delivery.started":
            assert start(payload) == []
        tick()
        state = _draw_state(server, records)
        after_step(seq)
        seen.append((state, server.window_field(_ISSUE, "window_name")))
    return seen


def _holds_state_word(name: str) -> str | None:
    """The state word ``name`` holds as a whole word, or None."""
    for word in _STATE_WORDS:
        if re.search(rf"\b{re.escape(word)}\b", name, flags=re.IGNORECASE):
            return word
    return None


def name_faults(seen: list[tuple[str, str | None]]) -> list[str]:
    """Every break of TMUX-R4 in the names read step by step, as one sentence each."""
    faults: list[str] = []
    first = seen[0][1] if seen else None
    for step, (state, name) in enumerate(seen, start=1):
        if name is None:
            faults.append(f"step {step} ({state}): the window is gone")
            continue
        if name != first:
            faults.append(f"step {step} ({state}): the name {name!r} differs from {first!r}")
        word = _holds_state_word(name)
        if word is not None:
            faults.append(f"step {step} ({state}): the name {name!r} holds the state word {word!r}")
    return faults


def test_a_delivery_window_keeps_its_name_from_start_to_merge(
    server: _Server, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The window is named ``42`` at every step while its state runs from running to done."""
    needs: list[str] = []

    def read_need(_step: int) -> None:
        needs.append(server.window_field(_ISSUE, "@devorg_need") or "")

    seen = _play(server, monkeypatch, tmp_path / "claims", after_step=read_need)

    assert name_faults(seen) == []
    assert {name for _, name in seen} == {str(_ISSUE)}
    states = [state for state, _ in seen]
    assert states[0] == "running"
    assert "checking" in states
    assert states[-1] == "done"  # the merge was played, and the state moved with it
    # The question the operator was asked showed in an option, not in the name.
    assert needs[_ASKED - 1] == "question"
    assert needs[_ASKED] == ""
    assert not any(words[3] == "rename-window" for words in server.sent)


def test_a_renamed_window_or_a_state_word_in_its_name_is_caught(
    server: _Server, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A name that changes midway, or one holding a state word, makes the check fail."""

    def rename_at_merge(step: int) -> None:
        if step == len(_STEPS):
            window_id = TmuxSessions(run=server.run).delivery_window_id(_ISSUE)
            server.run(["tmux", "rename-window", "-t", f"{DEVORG}:{window_id}", f"{_ISSUE} [done]"])

    seen = _play(server, monkeypatch, tmp_path / "claims", after_step=rename_at_merge)

    faults = name_faults(seen)
    assert len(faults) == 2
    assert "differs from '42'" in faults[0]
    assert "holds the state word 'done'" in faults[1]
    assert name_faults([("running", "42"), ("needs you", "42 needs you")]) != []
    assert name_faults([("running", "42"), ("done", "43")]) != []
