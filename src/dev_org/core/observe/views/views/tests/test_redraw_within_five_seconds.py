"""A view draws a new event within 5 seconds, and draws again at least every 5 (TMUX-R12).

A delivery window the operator relies on must never show old state for long:
a slower poll, or a read that blocks, would leave it behind. These tests run
the real :class:`dev_org.core.observe.views.views.windows.ViewLoop` on a fake clock, so no
test waits 5 real seconds. The first writes an event into a test log and
times the frame that shows it. The others read the ``@devorg_drawn`` mark
back from a tmux server the test started itself and names with ``-S``, and
never from any other (TMUX-R27, issue #6448).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

import pytest

from dev_org.core.observe.views.views.windows import REDRAW_INTERVAL_S, ViewLoop, in_place_frame
from dev_org.core.run.sessions.tmux import TmuxSessions
from dev_org.core.run.sessions.tmux.names import window_target
from dev_org.foundation.state.trace_records.trace import RawTraceTail

#: The fake clock's start, in whole seconds since 1970.
START = 1_796_200_000.0

#: How long the fake clock runs before the loop is told to stop.
RUN_FOR_S = 30.0

#: One tmux call on the private server: the command in, its code and output back.
Runner = Callable[[list[str]], tuple[int, str]]


@dataclass
class FakeClock:
    """A clock that moves only when the loop sleeps or a round takes time.

    ``due`` holds the writes to make once the clock reaches their moment, so
    an event lands between two drawings, as it does in a live log.
    """

    now: float = START
    due: list[tuple[float, Callable[[], None]]] = field(default_factory=list)

    def time(self) -> float:
        """The fake time now."""
        return self.now

    def sleep(self, seconds: float) -> None:
        """Move the clock on, then make every write that has come due."""
        self.now += seconds
        for moment, write in [entry for entry in self.due if entry[0] <= self.now]:
            write()
            self.due.remove((moment, write))


@dataclass
class PrivateTmux:
    """A tmux server of the test's own: its socket and every call made on it."""

    socket: str
    run: Runner
    calls: list[list[str]] = field(default_factory=list)
    envs: list[dict[str, str]] = field(default_factory=list)


@pytest.fixture
def private_tmux() -> Iterator[PrivateTmux]:
    """A tmux server this test started itself; every call names its socket with ``-S``.

    The socket sits in a short folder of its own under ``/tmp``, since a deep
    ``tmp_path`` can pass the length a socket's path may have.
    """
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    socket_dir = Path(tempfile.mkdtemp(prefix="rd-", dir="/tmp"))
    socket = str(socket_dir / "redraw.sock")
    env = {**os.environ, "TMUX_TMPDIR": str(socket_dir)}
    env.pop("TMUX", None)
    env.pop("TMUX_PANE", None)
    server = PrivateTmux(socket=socket, run=lambda _command: (1, ""))

    def run(command: list[str]) -> tuple[int, str]:
        full = ["tmux", "-S", socket, *command[1:]]
        server.calls.append(full)
        server.envs.append(env)
        done = subprocess.run(full, capture_output=True, text=True, env=env, check=False)
        return done.returncode, done.stdout + done.stderr

    server.run = run
    code, out = run(["tmux", "new-session", "-d", "-s", "probe", "-n", "x"])
    if code != 0:
        pytest.skip(f"cannot start a private tmux server: {out.strip()}")
    yield server
    # The server is this test's own, on its own socket: never the operator's.
    run(["tmux", "kill-server"])
    shutil.rmtree(socket_dir, ignore_errors=True)


def _append(log: Path, event_type: str) -> Callable[[], None]:
    """A write of one event to the end of the test log."""

    def write() -> None:
        with log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"event_type": event_type, "issue": 13}) + "\n")

    return write


def _first_frame_with(frames: list[tuple[float, str]], word: str) -> float:
    """The fake time of the first drawn frame that shows ``word``."""
    return next(moment for moment, frame in frames if word in frame)


def test_a_new_event_is_drawn_within_five_seconds(tmp_path: Path) -> None:
    """TMUX-R12: an event written between two drawings is on the screen 5 seconds later."""
    log = tmp_path / "follow.jsonl"
    log.write_text("", encoding="utf-8")
    clock = FakeClock()
    written_at = START + 7.3
    clock.due.append((written_at, _append(log, "delivery.started")))
    tail = RawTraceTail(log)
    seen: list[str] = []
    frames: list[tuple[float, str]] = []

    def refresh() -> bool:
        seen.extend(str(record["event_type"]) for record in tail.read())
        frames.append((clock.time(), in_place_frame(["#13", *seen])))
        return clock.time() < START + RUN_FOR_S

    ViewLoop(refresh, sleep=clock.sleep, clock=clock.time).run()

    drawn_at = _first_frame_with(frames, "delivery.started")
    assert written_at <= drawn_at <= written_at + REDRAW_INTERVAL_S


def _window(server: PrivateTmux) -> tuple[TmuxSessions, str]:
    """The service bound to the private server, and the id of one delivery window."""
    service = TmuxSessions(run=server.run)
    service.ensure_devorg_frame()
    window_id, diagnostics = service.ensure_issue_window(13)
    assert diagnostics == []
    assert window_id is not None
    return service, window_id


def _drawn(service: TmuxSessions, target: str) -> int:
    """The ``@devorg_drawn`` tmux holds on the window, read back from the server."""
    code, out = service.run(
        ["tmux", "show-options", "-v", "-w", "-q", "-t", window_target(target), "@devorg_drawn"]
    )
    assert code == 0, out
    return int(out.strip())


def _marks_with_no_event(server: PrivateTmux, *, round_takes: float) -> list[int]:
    """Run the loop with no event at all; the marks tmux held after each round.

    Each round takes ``round_takes`` fake seconds to read before it draws, as a
    slow read of the log would.
    """
    service, target = _window(server)
    clock = FakeClock()
    marks: list[int] = []

    def refresh() -> bool:
        clock.now += round_takes
        assert service.write_window_drawn(target, "running", "●", drawn_at=int(clock.time())) == []
        marks.append(_drawn(service, target))
        return clock.time() < START + RUN_FOR_S

    ViewLoop(refresh, sleep=clock.sleep, clock=clock.time).run()
    return marks


def test_the_view_draws_again_within_five_seconds_with_no_event(private_tmux: PrivateTmux) -> None:
    """TMUX-R12: with nothing new and a slow read, ``@devorg_drawn`` moves at least every 5 s."""
    marks = _marks_with_no_event(private_tmux, round_takes=3.0)

    assert len(marks) >= RUN_FOR_S // REDRAW_INTERVAL_S
    gaps = [later - earlier for earlier, later in pairwise(marks)]
    assert all(0 < gap <= REDRAW_INTERVAL_S for gap in gaps), gaps


def test_the_redraw_tests_talk_only_to_their_own_tmux_server(private_tmux: PrivateTmux) -> None:
    """TMUX-R27: every tmux call names the test's own socket, with the outer server unset."""
    _marks_with_no_event(private_tmux, round_takes=1.0)

    assert private_tmux.calls, "the loop made no tmux call"
    assert all(call[:3] == ["tmux", "-S", private_tmux.socket] for call in private_tmux.calls)
    assert all("TMUX" not in env for env in private_tmux.envs)
    assert all(Path(env["TMUX_TMPDIR"]) == Path(private_tmux.socket).parent for env in private_tmux.envs)
